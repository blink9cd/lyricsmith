import Foundation

/// The environment the app's commands run in. An app opened from the Dock inherits
/// launchd's short `PATH`, so a tool that finds its helpers on the shell's `PATH` would not
/// find them; the install records the shell's `PATH` in the settings, and it is used here.
public enum ChildEnvironment {
  /// The `PATH` variable's name.
  static let pathKey = "PATH"

  /// *inherited* with `PATH` replaced by the settings' `path` when that is a non-empty
  /// string; every other variable passes through as it is.
  public static func make(inherited: [String: String], settings: AppSettings)
    -> [String: String]
  {
    var environment = inherited
    if let path = settings.path, !path.isEmpty { environment[pathKey] = path }
    return environment
  }
}
