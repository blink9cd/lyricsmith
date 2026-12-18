import Foundation

/// What the installed app knows about its tool, baked at install into
/// `Contents/Resources/dock-app.json`: its names, its URL scheme, the argv prefix every
/// command starts with, and the items it takes.
public struct AppSettings: Decodable, Sendable {
  /// The manifest's `name`.
  public let name: String
  /// The window's title and the bundle's name.
  public let displayName: String
  /// The URL scheme the runner hands results back through, `<name>-dock`.
  public let scheme: String
  /// The interpreter that runs the tool's entry, as an absolute path.
  public let interpreter: String
  /// The tool's dock entry script, as an absolute path.
  public let entry: String
  /// The items a drop may hold.
  public let accepts: Accepts
  /// The shell's `PATH`, recorded at install so the commands find what the tool calls;
  /// nil in settings written before it was recorded.
  public let path: String?
  /// The tool settings the manifest declares, in declaration order; none when it declares
  /// none, as every app installed before tool settings existed.
  public let toolSettings: [SettingSpec]
  /// The titles of the groups the Settings window opens collapsed.
  public let collapsedGroups: [String]

  enum CodingKeys: String, CodingKey {
    case name, scheme, interpreter, entry, accepts, path
    case displayName = "display_name"
    case toolSettings = "settings"
    case collapsedGroups = "collapsed_groups"
  }

  /// `path`, `settings`, and `collapsed_groups` may be absent: the kit writes each only
  /// when it has one.
  public init(from decoder: Decoder) throws {
    let keyed = try decoder.container(keyedBy: CodingKeys.self)
    name = try keyed.decode(String.self, forKey: .name)
    displayName = try keyed.decode(String.self, forKey: .displayName)
    scheme = try keyed.decode(String.self, forKey: .scheme)
    interpreter = try keyed.decode(String.self, forKey: .interpreter)
    entry = try keyed.decode(String.self, forKey: .entry)
    accepts = try keyed.decode(Accepts.self, forKey: .accepts)
    path = try keyed.decodeIfPresent(String.self, forKey: .path)
    toolSettings = try keyed.decodeIfPresent([SettingSpec].self, forKey: .toolSettings) ?? []
    collapsedGroups = try keyed.decodeIfPresent([String].self, forKey: .collapsedGroups) ?? []
  }
}

/// The manifest's `accepts`: folders, files by extension, or both.
public struct Accepts: Decodable, Sendable, Equatable {
  /// Whether a folder is an item.
  public let folders: Bool
  /// Lowercase extensions with their leading dot (`.mp3`, `.tar.gz`).
  public let extensions: [String]

  /// Whether a file or folder URL names an item. A folder is known by its URL's directory
  /// form, since this layer reads no file: the live layer hands folders over that way.
  public func takes(_ url: URL) -> Bool {
    if url.hasDirectoryPath { return folders }
    // The manifest's rule: the name ends with an extension, compared without regard to case.
    let name = url.lastPathComponent.lowercased()
    return extensions.contains { name.hasSuffix($0) }
  }

  /// The status line after a drop holding nothing *displayName* takes, naming what it does
  /// take: `Example Tool takes folders; nothing dropped was one.`
  public func refusal(displayName: String) -> String {
    var kinds: [String] = folders ? ["folders"] : []
    if !extensions.isEmpty { kinds.append(DropRun.list(extensions) + " files") }
    guard !kinds.isEmpty else { return "\(displayName) can't open what was dropped." }
    return "\(displayName) takes \(DropRun.list(kinds)); nothing dropped was one."
  }
}
