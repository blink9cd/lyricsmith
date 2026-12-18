// The pictures in the pane's strip, and the thumbnail decoder they share with the cover.
//
// Excluded from coverage as a real-host seam: it reads files through `RecordFile` and
// decodes them through ImageIO. Which pictures a row shows, which file each shows, and the
// caption under it are DockCore's (`Pictures`), tested there; these reads are tested in
// `PictureLoaderTests` against files of the test's own.
import AppKit
import DockCore
import ImageIO

/// A picture decoded small, with the size its header declares.
struct Thumbnail {
  let image: NSImage
  /// The source's pixel width and height as its header declares them, or nil when unsaid.
  let width: Int?
  let height: Int?

  /// *data* decoded off the main actor no larger than *maxPixelSize* on its longer side,
  /// or nil when it is no picture or declares a raster past ``CoverSpec/maxSourcePixels``.
  /// The declared size is read from the header first, since making even a small thumbnail
  /// can expand the whole source raster. ImageIO's thumbnail is asked for always, never
  /// the picture's own size, so the picture kept is small too.
  static func decode(_ data: Data, maxPixelSize: Int) async -> Thumbnail? {
    let decoded = await Task.detached { () -> Decoded? in
      let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: true,
        kCGImageSourceThumbnailMaxPixelSize: maxPixelSize,
        kCGImageSourceShouldCacheImmediately: true,
      ]
      guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
      let (width, height) = declaredSize(source)
      guard CoverSpec.admitsSource(width: width, height: height),
        let image = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
      else { return nil }
      return Decoded(image: image, width: width, height: height)
    }.value
    guard let decoded else { return nil }
    // A bitmap representation holds the decoded pixels as they are; `NSImage(cgImage:size:)`
    // would wrap them in a snapshot that redraws them at the screen's scale.
    let bitmap = NSBitmapImageRep(cgImage: decoded.image)
    let picture = NSImage(size: bitmap.size)
    picture.addRepresentation(bitmap)
    return Thumbnail(image: picture, width: decoded.width, height: decoded.height)
  }

  /// The thumbnail ImageIO made, off the main actor, and the size its source declares.
  private struct Decoded: Sendable {
    let image: CGImage
    let width: Int?
    let height: Int?
  }

  /// The pixel width and height *source*'s first picture declares. The properties come
  /// from the header alone; nothing is decoded.
  private static func declaredSize(_ source: CGImageSource) -> (Int?, Int?) {
    let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any]
    return (
      (properties?[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue,
      (properties?[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue
    )
  }
}

/// One picture of the strip, as read: the thumbnail, and its header's pixels and file's
/// bytes for the caption under it (``Pictures/caption(width:height:bytes:)``).
struct LoadedPicture {
  let image: NSImage
  let width: Int?
  let height: Int?
  let bytes: Int?
}

/// Reads and caches the strip's pictures, each by its item and path until the item is
/// evicted, which the window does whenever a job of that item finishes.
@MainActor
final class PictureLoader {
  /// One cached read: the picture, or nil when it was refused or is no picture.
  private struct Entry {
    let picture: LoadedPicture?
  }

  /// Each read so far, by item and path.
  private var cache: [String: Entry] = [:]
  /// Each item's generation, bumped by ``evict(item:)``.
  private var generations = ItemGenerations()

  /// The picture at *path* inside *item*, read once and then cached; nil when it is
  /// refused (``readPlain(path:item:)``), past ``CoverSpec/maxBytes``, or no picture.
  func picture(path: String, item: String) async -> LoadedPicture? {
    let key = Self.key(item: item) + path
    if let cached = cache[key] { return cached.picture }
    let generation = generations.current(item)
    let loaded = await Self.load(path: path, item: item)
    // An eviction while this read ran means the file may have changed under it.
    if generations.admits(generation, item: item) { cache[key] = Entry(picture: loaded) }
    return loaded
  }

  /// Drop every cached picture of *item*, so each is read again when next asked for, and
  /// any read of it still under way stores nothing.
  func evict(item: String) {
    generations.bump(item)
    let prefix = Self.key(item: item)
    cache = cache.filter { !$0.key.hasPrefix(prefix) }
  }

  /// The cache key's start for *item*: a path never holds a NUL, so no other item's keys
  /// start with it.
  private static func key(item: String) -> String {
    item + "\u{0}"
  }

  /// *path*'s picture decoded at ``Pictures/maxPixelSize``, with its facts, or nil.
  nonisolated private static func load(path: String, item: String) async -> LoadedPicture? {
    let data = await Task.detached { readPlain(path: path, item: item) }.value
    guard let data, CoverSpec.admits(byteCount: data.count),
      let thumbnail = await Thumbnail.decode(data, maxPixelSize: Pictures.maxPixelSize)
    else { return nil }
    return LoadedPicture(
      image: thumbnail.image, width: thumbnail.width, height: thumbnail.height,
      bytes: data.count)
  }

  /// At most ``CoverSpec/maxBytes`` plus one bytes of *path*, read through
  /// ``RecordFile/read(path:inside:maxBytes:)``, but only when no part of the path below
  /// *item* is a link: each folder along it is a folder and the file a regular file, by
  /// `lstat`. The record reader alone would follow a link that stays inside the item.
  nonisolated static func readPlain(path: String, item: String) -> Data? {
    let base = item.hasSuffix("/") ? String(item.dropLast()) : item
    guard path.hasPrefix(base + "/"),
      let folder = ItemURLs.canonicalPath(URL(filePath: base))
    else { return nil }
    let parts = path.dropFirst(base.count + 1)
      .split(separator: "/", omittingEmptySubsequences: false)
    guard !parts.contains(where: { $0.isEmpty || $0 == "." || $0 == ".." }) else { return nil }
    var walked = folder
    for (index, part) in parts.enumerated() {
      walked += "/" + part
      let wanted = index == parts.count - 1 ? S_IFREG : S_IFDIR
      var info = stat()
      guard lstat(walked, &info) == 0, info.st_mode & S_IFMT == wanted else { return nil }
    }
    return RecordFile.read(path: walked, inside: folder, maxBytes: CoverSpec.maxBytes)
  }
}
