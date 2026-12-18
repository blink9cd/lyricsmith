// The picture strip above a finished row's track table: the item's current cover, then
// each picture the row shows, with its action's button under it.
//
// Excluded from coverage as a real-host seam: a SwiftUI view over what the model read.
// Which pictures show, which file each shows, the caption under each, and every button's
// title, state and reason are DockCore's (`Pictures`, `PaneButton`).
import AppKit
import DockCore
import SwiftUI

/// One picture of the strip: what the manifest declares, and the file as read, or nil
/// when it could not be (its caption then reads ``Pictures/unreadable``).
struct StripPicture {
  let info: PictureInfo
  let picture: LoadedPicture?
}

/// What the strip shows: the item's cover, or nil for `No cover`, and at least one
/// picture whose file exists. The model sets none at all when no such file exists.
struct PictureStripContent {
  let current: CoverLoader.Cover?
  let pictures: [StripPicture]
}

/// `Current`, then each picture, side by side and scrolling sideways when the pane is
/// narrow: each at ``side`` points with its label above and its size line below, and under
/// each picture but `Current` its action's button, built as the fixed row builds one.
struct PictureStrip: View {
  /// A picture's side, in points.
  static let side: CGFloat = 160
  /// The caption over the item's own cover.
  static let currentLabel = "Current"
  /// What stands in for the cover when the item has none.
  static let noCover = "No cover"

  let content: PictureStripContent
  let detail: RunDetail
  /// What pressing a picture's button does: the pane's own press.
  let press: (PaneIntent) -> Void

  var body: some View {
    ScrollView(.horizontal) {
      HStack(alignment: .top, spacing: 16) {
        tile(
          Self.currentLabel, image: content.current?.image, standIn: Self.noCover,
          caption: currentCaption)
        ForEach(Array(content.pictures.enumerated()), id: \.offset) { _, shown in
          VStack(spacing: 6) {
            tile(
              shown.info.label, image: shown.picture?.image, standIn: "",
              caption: caption(shown.picture))
            if let button = detail.button(for: shown.info) {
              PaneButtonView(button: button, press: press)
            }
          }
        }
      }
      .padding(.bottom, 4)
    }
  }

  /// The size line under `Current`, or none under `No cover`.
  private var currentCaption: String? {
    content.current.map {
      Pictures.caption(width: $0.width, height: $0.height, bytes: $0.bytes)
    }
  }

  /// The size line under a picture: ``Pictures/unreadable`` when it was not read.
  private func caption(_ picture: LoadedPicture?) -> String {
    Pictures.caption(width: picture?.width, height: picture?.height, bytes: picture?.bytes)
  }

  /// *label* over *image* at ``side`` points, or *standIn* there when there is none, over
  /// *caption* when there is one.
  private func tile(
    _ label: String, image: NSImage?, standIn: String, caption: String?
  ) -> some View {
    VStack(spacing: 4) {
      Text(label).font(.headline).lineLimit(1)
      Group {
        if let image {
          Image(nsImage: image).resizable().scaledToFit()
        } else {
          Text(standIn).foregroundStyle(.secondary)
        }
      }
      .frame(width: Self.side, height: Self.side)
      .background(.quaternary.opacity(0.4))
      if let caption {
        Text(caption).font(.caption).foregroundStyle(.secondary).monospacedDigit()
      }
    }
    .frame(width: Self.side)
  }
}
