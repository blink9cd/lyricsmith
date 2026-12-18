import Foundation

/// One row of the selected run's track table.
public struct TrackRow: Identifiable, Sendable {
  /// How a row's outcome is drawn.
  public enum Tone: Sendable {
    /// Finished well.
    case done
    /// Nothing to do.
    case quiet
    /// Worth a look: the outcome's tone, or a non-empty flag list.
    case look
    /// An outcome the manifest gives no tone, or a track not reached.
    case neutral
    /// The outcome could not be read.
    case unavailable
  }

  /// The track's place in the record's list.
  public let id: Int
  public let name: String
  public let outcome: String
  public let tone: Tone
  /// One value per detail column, in the spec's order.
  public let details: [String]
  /// The gray lines under the row, from ``TrackReasons``; empty unless the tone is `look`.
  public let reasons: [String]
}

/// How far a run has come: the rows no longer pending, out of all of them.
public struct TrackProgress: Equatable, Sendable {
  public let done: Int
  public let total: Int

  /// The progress *rows* show: every row but a pending one counts as done.
  public static func of(_ rows: [TrackRow]) -> TrackProgress {
    TrackProgress(done: rows.filter { $0.outcome != TrackRecord.pending }.count, total: rows.count)
  }
}

/// Why a run's record could not be shown: the whole tracks pane says so.
public enum RecordUnavailable: Error, Equatable, Sendable {
  /// Over ``TrackRecord/maxBytes``.
  case tooLarge
  /// Not JSON, or JSON that is not an object.
  case unreadable
  /// The record's format is not the one the spec reads; the value found, as text.
  case format(String)
  /// The list of tracks is missing or is not a list.
  case missingList

  /// The pane's text.
  public var message: String {
    if case .format(let found) = self {
      return "\(TrackRecord.unavailable): record format \(found)"
    }
    return TrackRecord.unavailable
  }
}

/// A run record read through a ``TracksSpec``, never through a field name in code. What
/// it cannot read it says, cell by cell, rather than hiding the row.
public enum TrackRecord {
  /// The largest record read; a larger one is refused before it is parsed.
  public static let maxBytes = 8 * 1024 * 1024
  /// A cell, or a whole record, that could not be read.
  public static let unavailable = "unavailable"
  /// The outcome of a track whose `unreached` field is `null`.
  public static let notReached = "not reached"
  /// The outcome of a track whose `unreached` field is `null` while its run still runs.
  public static let pending = "pending"
  /// How the record writes a format that is missing.
  static let noFormat = "none"

  /// The record's tracks as rows, or why the whole record is unavailable. While *running*,
  /// a track not reached yet reads ``pending`` rather than ``notReached``.
  public static func rows(
    _ data: Data, spec: TracksSpec, running: Bool = false
  ) -> Result<[TrackRow], RecordUnavailable> {
    guard data.count <= maxBytes else { return .failure(.tooLarge) }
    guard let record = try? JSONDecoder().decode(JSONValue.self, from: data),
      case .object = record
    else {
      return .failure(.unreadable)
    }
    let schema = record.value(at: spec.schemaField)
    guard schema == .number(Double(spec.schemaValue)) else {
      return .failure(.format(schema?.shown ?? noFormat))
    }
    guard case .array(let tracks)? = record.value(at: spec.listField) else {
      return .failure(.missingList)
    }
    return .success(
      tracks.enumerated().map {
        row(id: $0.offset, track: $0.element, spec: spec, running: running)
      })
  }

  /// One track's row: every cell read on its own, so one bad field spoils only its cell.
  static func row(id: Int, track: JSONValue, spec: TracksSpec, running: Bool) -> TrackRow {
    guard case .object = track else {
      let blank = spec.detailFields.map { _ in unavailable }
      return TrackRow(
        id: id, name: unavailable, outcome: unavailable, tone: .unavailable, details: blank,
        reasons: [])
    }
    let name = text(track.value(at: spec.nameField)) ?? unavailable
    if track.value(at: spec.unreachedField) == .null {
      let blank = spec.detailFields.map { _ in "" }
      return TrackRow(
        id: id, name: name, outcome: running ? pending : notReached, tone: .neutral,
        details: blank, reasons: [])
    }
    let details = spec.detailFields.map { cell(track.value(at: $0.path)) }
    // An override speaks for the track whatever its outcome field holds: a stopped track's
    // record still says `error`, and an override reads old records and new alike.
    if let override = spec.overrides.first(where: {
      track.value(at: $0.path) == .string($0.equals)
    }) {
      return TrackRow(
        id: id, name: name, outcome: override.outcome, tone: tone(override.tone),
        details: details, reasons: [])
    }
    guard case .string(let outcome)? = track.value(at: spec.outcomeField) else {
      return TrackRow(
        id: id, name: name, outcome: unavailable, tone: .unavailable, details: details,
        reasons: [])
    }
    let flagged = spec.lookIfNonempty.contains { isNonEmptyList(track.value(at: $0)) }
    let tone = flagged ? .look : self.tone(spec.outcomes[outcome])
    let reasons =
      tone == .look ? TrackReasons.lines(track: track, outcome: outcome, spec: spec) : []
    return TrackRow(
      id: id, name: name, outcome: outcome, tone: tone, details: details, reasons: reasons)
  }

  /// A detail cell: a string, number, or flag as text, `null` as blank, and anything else,
  /// a missing field included, unavailable.
  static func cell(_ value: JSONValue?) -> String {
    guard let value else { return unavailable }
    switch value {
    case .null: return ""
    case .bool, .number: return value.shown
    case .string(let found): return found
    case .array, .object: return unavailable
    }
  }

  /// A string value, or nil for anything else.
  static func text(_ value: JSONValue?) -> String? {
    guard case .string(let found)? = value else { return nil }
    return found
  }

  /// Whether *value* is a list holding at least one entry.
  static func isNonEmptyList(_ value: JSONValue?) -> Bool {
    guard case .array(let items)? = value else { return false }
    return !items.isEmpty
  }

  /// The tone the manifest gives an outcome; one it does not name is neutral.
  static func tone(_ named: String?) -> TrackRow.Tone {
    switch named {
    case "done": return .done
    case "quiet": return .quiet
    case "look": return .look
    default: return .neutral
    }
  }
}
