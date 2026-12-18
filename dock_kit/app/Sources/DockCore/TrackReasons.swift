import Foundation

/// The gray lines under a row worth a look: why it was flagged, why it failed, or what its
/// outcome means, each worded by the manifest's `reasons` and `notes`, never in code.
public enum TrackReasons {
  /// The most lines a row shows; past it the last line counts the rest.
  public static let maxLines = 5

  /// The lines for one track: each reason source in spec order, then the outcome's note;
  /// past ``maxLines``, the last line reads `and <n> more`.
  public static func lines(track: JSONValue, outcome: String, spec: TracksSpec) -> [String] {
    var lines = spec.reasons.flatMap { source in
      objects(at: track.value(at: source.path)).map { fill(source.text, from: $0) }
    }
    if let note = spec.notes[outcome] { lines.append(note) }
    guard lines.count > maxLines else { return lines }
    let shown = maxLines - 1
    return Array(lines.prefix(shown)) + ["and \(lines.count - shown) more"]
  }

  /// What a reason path reaches, as the values that each give one line: an object gives
  /// itself, a list each of its entries, and anything else, a missing field included, none.
  /// A list entry that is not an object still gives its line, every placeholder in it
  /// unavailable, so a flag of a shape the manifest did not expect is never hidden.
  static func objects(at value: JSONValue?) -> [JSONValue] {
    guard let value else { return [] }
    switch value {
    case .object: return [value]
    case .array(let items): return items
    default: return []
    }
  }

  /// *template* with each `{name}` filled from that key of *object*: a string as itself, a
  /// number or flag as text, and anything else, a missing key included, `unavailable`. Text
  /// in braces that is not a plain lowercase name stays as written.
  static func fill(_ template: String, from object: JSONValue) -> String {
    template.replacing(#/\{([a-z_][a-z0-9_]*)\}/#) { match in
      shown(object.value(at: String(match.output.1)))
    }
  }

  /// One placeholder's text.
  static func shown(_ value: JSONValue?) -> String {
    guard let value else { return TrackRecord.unavailable }
    switch value {
    case .string(let text): return text
    case .number, .bool: return value.shown
    default: return TrackRecord.unavailable
    }
  }
}
