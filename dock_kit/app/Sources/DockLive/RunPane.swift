// The selected run: its cover and progress while it runs, its pictures once it finished,
// its tracks, and its buttons.
//
// Excluded from coverage as a real-host seam: a SwiftUI pane over DockCore's detail and
// track rows. Which buttons show, what each runs and asks first, which pictures show, what
// a row and its reason lines say, and how far a run has come are DockCore's.
import AppKit
import DockCore
import SwiftUI

/// The selected run's title and subtitle (beside its cover while it runs), a waiting job's
/// line under them, its progress bar, a finished row's picture strip (each pictured action's
/// button under its picture), its track table (read through its action's own guide when it
/// has one) or why it has none, and its fixed row of buttons: Show in Finder, each
/// follow-up action no picture shows, Stop, and Remove, those that do not apply grayed.
struct RunPane: View {
  /// The cover's side, in points.
  static let coverSide: CGFloat = 64

  let model: StatusModel

  var body: some View {
    if let detail = model.detail {
      VStack(alignment: .leading, spacing: 12) {
        header(detail)
        progress(detail)
        if let strip = model.pictureStrip {
          PictureStrip(content: strip, detail: detail) { press($0, on: detail) }
        }
        if let text = model.noTrackListText {
          Text(text).foregroundStyle(.secondary)
          Spacer()
        } else {
          TrackTable(pane: model.tracks, columns: detail.tracks?.detailFields ?? [])
        }
        buttons(detail)
      }
      .padding(16)
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    } else {
      VStack(spacing: 12) {
        Image(nsImage: NSApp.applicationIconImage)
          .resizable()
          .frame(width: 96, height: 96)
        Text(model.rows.isEmpty ? "Nothing has run yet." : "Choose a run.")
          .foregroundStyle(.secondary)
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }

  /// The title and summary, with the cover beside them when there is one.
  private func header(_ detail: RunDetail) -> some View {
    HStack(spacing: 12) {
      if let cover = model.cover {
        Image(nsImage: cover.image)
          .resizable()
          .scaledToFit()
          .frame(width: Self.coverSide, height: Self.coverSide)
      }
      VStack(alignment: .leading, spacing: 2) {
        Text(detail.row.title).font(.title2)
        Text(detail.row.subtitle).foregroundStyle(.secondary)
        if let note = detail.waitNote {
          Text(note).foregroundStyle(.secondary)
        }
      }
    }
  }

  /// The running run's determinate progress bar, once its own record lists its tracks.
  @ViewBuilder
  private func progress(_ detail: RunDetail) -> some View {
    if model.selectionIsRunning, case .rows(let rows) = model.tracks, !rows.isEmpty {
      let done = TrackProgress.of(rows)
      ProgressView(value: Double(done.done), total: Double(done.total))
    }
  }

  /// The pane's fixed row of buttons, in DockCore's order, wrapping to a new
  /// line when the pane is narrow; each a ``PaneButtonView``, as each picture's button is.
  private func buttons(_ detail: RunDetail) -> some View {
    WrappingRow {
      ForEach(Array(detail.buttons.enumerated()), id: \.offset) { _, button in
        PaneButtonView(button: button) { press($0, on: detail) }
      }
    }
  }

  /// What pressing a button with *intent* does: reveal the item, or ask the model to run it.
  private func press(_ intent: PaneIntent, on detail: RunDetail) {
    switch intent {
    case .reveal: model.reveal(detail)
    case .perform(let action): model.request(action, on: detail)
    }
  }
}

/// The track table: a name, an outcome drawn in its tone, and one column per detail, with
/// each row's reason lines under it in gray, across every column.
struct TrackTable: View {
  let pane: TrackPane
  let columns: [DetailField]

  var body: some View {
    switch pane {
    case .none:
      Spacer()
    case .unavailable(let text):
      Text(text).foregroundStyle(.secondary)
      Spacer()
    case .rows(let rows):
      ScrollView {
        Grid(alignment: .leading, horizontalSpacing: 16, verticalSpacing: 4) {
          GridRow {
            Text("Track").bold()
            Text("Outcome").bold()
            ForEach(columns, id: \.title) { Text($0.title).bold() }
          }
          Divider()
          ForEach(rows) { row in
            GridRow {
              Text(row.name).lineLimit(1)
              Text(row.outcome).foregroundStyle(Self.color(row.tone))
              ForEach(Array(row.details.enumerated()), id: \.offset) { Text($0.element) }
            }
            if !row.reasons.isEmpty {
              GridRow {
                reasons(row.reasons)
                  .gridCellColumns(2 + columns.count)
              }
            }
          }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
      }
    }
  }

  /// A row's reason lines, in the caption font and gray.
  private func reasons(_ lines: [String]) -> some View {
    VStack(alignment: .leading, spacing: 1) {
      ForEach(Array(lines.enumerated()), id: \.offset) { Text($0.element) }
    }
    .font(.caption)
    .foregroundStyle(.secondary)
    .padding(.leading, 12)
  }

  /// The color an outcome's tone is drawn in.
  static func color(_ tone: TrackRow.Tone) -> Color {
    switch tone {
    case .done: return .green
    case .quiet: return .secondary
    case .look: return .orange
    case .neutral: return .primary
    case .unavailable: return .red
    }
  }
}
