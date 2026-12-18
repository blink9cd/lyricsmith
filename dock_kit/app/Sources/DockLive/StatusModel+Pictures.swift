// The picture strip's state: which pictures the selected finished row shows, read from
// the item's folder, and the caches dropped when a job of an item finishes.
//
// Excluded from coverage as a real-host seam: it reads files through `PictureLoader` and
// `CoverLoader`. Which pictures show, which file each shows, which items finished between
// two reads, and the `Current` lookup are DockCore's (`Pictures`, `CoverRequest`).
import DockCore
import Foundation

extension StatusModel {
  /// Drop the cached covers and pictures of every item a job of which finished between
  /// *previous* and *current*, so `Current` is the new cover after a run replaced it.
  func evictFinished(previous: StatusDocument?, current: StatusDocument) {
    for item in Pictures.finishedItems(previous: previous, current: current) {
      covers.evict(item: item)
      pictures.evict(item: item)
    }
  }

  /// Hide the strip until it is loaded again.
  func clearPictures() {
    loadedPictures = nil
    pictureStrip = nil
  }

  /// Load the strip of the selected run when it is a finished row with pictures to show
  /// (``Pictures/shown(for:)``), else hide it; waits while ``tracks`` holds another run's
  /// rows, since loading the cover then calls this again. An unchanged strip is not read
  /// again; the key holds the item's newest finished job, so a new finish reads it again.
  func loadPictures() {
    guard loadedRecord == tracksRecord else { return }
    guard let detail, let status, detail.record != nil else { return clearPictures() }
    let shown = Pictures.shown(for: detail)
    guard !shown.isEmpty else { return clearPictures() }
    var rows: [TrackRow] = []
    if case .rows(let read) = tracks { rows = read }
    let request = CoverRequest.current(detail: detail, spec: status.cover, rows: rows)
    let newest = Pictures.newestFinished(item: detail.item, in: status) ?? ""
    let key = [detail.row.id, newest, request?.firstTrack ?? "", "\(shown)"]
      .joined(separator: "\u{0}")
    guard key != loadedPictures else { return }
    loadedPictures = key
    let item = detail.item
    hold { [weak self] in
      guard let self else { return }
      let content = await readStrip(shown, item: item, current: request)
      if loadedPictures == key { pictureStrip = content }
    }
  }

  /// The strip of *shown* on *item*: nil when none of its files exists, else `Current`
  /// (nil when *current* is nil or finds no cover) and each picture whose file exists
  /// (``Pictures/strip(shown:item:exists:)``).
  private func readStrip(
    _ shown: [PictureInfo], item: String, current: CoverRequest?
  ) async -> PictureStripContent? {
    let found = await Task.detached {
      Pictures.strip(shown: shown, item: item, exists: FileManager.default.fileExists(atPath:))
    }.value
    guard let found else { return nil }
    var pictured: [StripPicture] = []
    for each in found {
      let picture = await pictures.picture(path: each.path, item: item)
      pictured.append(StripPicture(info: each.info, picture: picture))
    }
    return PictureStripContent(current: await currentCover(current), pictures: pictured)
  }

  /// The item's cover at the strip's size, or nil when the manifest names none or none
  /// is found, which the strip shows as `No cover`.
  private func currentCover(_ request: CoverRequest?) async -> CoverLoader.Cover? {
    guard let request else { return nil }
    let found = await covers.cover(
      item: request.item, spec: request.spec, firstTrack: request.firstTrack,
      maxPixelSize: Pictures.maxPixelSize)
    return found.source == .appIcon ? nil : found
  }
}
