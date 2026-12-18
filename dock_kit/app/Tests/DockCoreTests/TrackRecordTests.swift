import Foundation
import Testing

@testable import DockCore

// A run record read through the tracks section: every row of the "what the window meets"
// table, from a record shaped like a lyrics tool's (`schema` 1, `tracks[].path`, `after`
// null or holding `status`, `source`, `kind`, and `check.flags`).

/// The record fixture's rows; a refused record fails the test.
private func fixtureRows() throws -> [TrackRow] {
  try TrackRecord.rows(fixture("record.json"), spec: tracksFixture()).get()
}

@Test func aWrittenTrackIsDoneWithItsDetails() throws {
  let row = try fixtureRows()[0]
  #expect(row.id == 0)
  #expect(row.name == "01 Morning Ferry.mp3")
  #expect(row.outcome == "written")
  #expect(row.tone == .done)
  #expect(row.details == ["provider-a", "synced"])
}

@Test func aNullDetailIsBlankAndAQuietOutcomeIsQuiet() throws {
  let row = try fixtureRows()[1]
  #expect(row.tone == .quiet)
  #expect(row.details == ["", "plain"])
}

@Test func aNonEmptyFlagListMarksTheTrackForALook() throws {
  let row = try fixtureRows()[2]
  #expect(row.outcome == "written")
  #expect(row.tone == .look)
}

@Test func anUnknownOutcomeIsShownVerbatimInTheNeutralTone() throws {
  let row = try fixtureRows()[3]
  #expect(row.outcome == "kept existing")
  #expect(row.tone == .neutral)
  // A whole number reads as one.
  #expect(row.details == ["file", "2"])
}

@Test func aNullAfterIsNotReached() throws {
  let row = try fixtureRows()[4]
  #expect(row.name == "05 Long Way Round.mp3")
  #expect(row.outcome == TrackRecord.notReached)
  #expect(row.tone == .neutral)
  #expect(row.details == ["", ""])
}

@Test func aMissingNameOrAWronglyTypedDetailIsUnavailableInThatCellOnly() throws {
  let row = try fixtureRows()[5]
  #expect(row.name == TrackRecord.unavailable)
  #expect(row.outcome == "not found")
  #expect(row.tone == .look)
  #expect(row.details == [TrackRecord.unavailable, "true"])
}

@Test func aSpecWithNoReasonsOrNotesGivesALookNoLines() throws {
  let row = try fixtureRows()[5]
  #expect(row.tone == .look)
  #expect(row.reasons.isEmpty)
}

@Test func aWronglyTypedOutcomeIsUnavailable() throws {
  let row = try fixtureRows()[6]
  #expect(row.name == "07 Last Light.mp3")
  #expect(row.outcome == TrackRecord.unavailable)
  #expect(row.tone == .unavailable)
  #expect(row.details == ["provider-a", "1.5"])
}

@Test func aTrackThatIsNotAnObjectIsUnavailableThroughout() throws {
  let row = try fixtureRows()[7]
  #expect(row.id == 7)
  #expect(row.name == TrackRecord.unavailable)
  #expect(row.outcome == TrackRecord.unavailable)
  #expect(row.tone == .unavailable)
  #expect(row.details == [TrackRecord.unavailable, TrackRecord.unavailable])
}

@Test func aMissingUnreachedFieldLeavesTheOutcomeToSpeak() throws {
  let record = json(#"{"schema": 1, "tracks": [{"path": "a.mp3"}]}"#)
  let row = try #require(try TrackRecord.rows(record, spec: tracksFixture()).get().first)
  #expect(row.outcome == TrackRecord.unavailable)
  #expect(row.details == [TrackRecord.unavailable, TrackRecord.unavailable])
}

@Test func anotherSchemaIsUnavailableNamingTheFormat() throws {
  let result = TrackRecord.rows(try fixture("record-schema2.json"), spec: try tracksFixture())
  #expect(result.failure == .format("2"))
  #expect(result.failure?.message == "unavailable: record format 2")
}

@Test func aSchemaOfAnotherTypeOrNoneIsNamedToo() throws {
  let spec = try tracksFixture()
  let text = TrackRecord.rows(json(#"{"schema": "one", "tracks": []}"#), spec: spec)
  #expect(text.failure?.message == "unavailable: record format one")
  let none = TrackRecord.rows(json(#"{"tracks": []}"#), spec: spec)
  #expect(none.failure?.message == "unavailable: record format none")
  let nested = TrackRecord.rows(json(#"{"schema": [1], "tracks": []}"#), spec: spec)
  #expect(nested.failure?.message == "unavailable: record format [1]")
}

@Test func aRecordThatIsNotJSONIsUnavailable() throws {
  let result = TrackRecord.rows(try fixture("record-not-json.txt"), spec: try tracksFixture())
  #expect(result.failure == .unreadable)
  #expect(result.failure?.message == "unavailable")
}

@Test func aRecordThatIsNotAnObjectIsUnavailable() throws {
  let result = TrackRecord.rows(json("[1]"), spec: try tracksFixture())
  #expect(result.failure == .unreadable)
}

@Test func anOversizedRecordIsUnavailableBeforeItIsParsed() throws {
  let big = Data(repeating: 0x20, count: TrackRecord.maxBytes + 1)
  let result = TrackRecord.rows(big, spec: try tracksFixture())
  #expect(result.failure == .tooLarge)
  #expect(result.failure?.message == "unavailable")
}

@Test func aMissingListIsUnavailable() throws {
  let result = TrackRecord.rows(json(#"{"schema": 1, "tracks": {}}"#), spec: try tracksFixture())
  #expect(result.failure == .missingList)
  #expect(result.failure?.message == "unavailable")
}

@Test func anEmptyListHasNoRows() throws {
  let rows = try TrackRecord.rows(json(#"{"schema": 1, "tracks": []}"#), spec: tracksFixture())
  #expect(try rows.get().isEmpty)
}

@Test func aFlagPathThatIsMissingOrNotAListMarksNothing() throws {
  let record = json(
    """
    {"schema": 1, "tracks": [
      {"path": "a.mp3", "after": {"status": "written", "source": "s", "kind": "k"}},
      {"path": "b.mp3", "after": {"status": "written", "source": "s", "kind": "k",
                                  "check": {"flags": "short"}}}
    ]}
    """)
  let rows = try TrackRecord.rows(record, spec: tracksFixture()).get()
  #expect(rows.map(\.tone) == [.done, .done])
}
