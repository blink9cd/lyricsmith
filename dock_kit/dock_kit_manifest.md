# dock_kit: the manifest

The format of the one JSON file a tool ships for the kit. The rest of the kit is in
[dock_kit.md](dock_kit.md).

## Manifest

One JSON object, at most 64 KiB (a bigger file is refused before it is parsed). A file
that is not valid UTF-8 JSON, including one nested too deeply or holding an integer too
long to read, is refused, never a crash. The object holds these keys, and either the
command keys below or `actions` (named actions, under "Named actions"), never both:

| Key | Type | Meaning |
| --- | --- | --- |
| `name` | string | The tool's name; one path part, used to name the kit's folders for it. |
| `action_title` | string | The Quick Action's menu title. |
| `accepts` | object | `folders` (true or false), `extensions` (a list such as `[".mp3"]`), and the optional `expand` (true or false). |
| `command` | list of strings | The argv run for one item. |
| `timeout_seconds` | number | How long one run may take; positive and finite. |
| `summary` | object | `pattern`, `sums`, `template` and the optional `defaults`, below. |
| `undo` | list of strings | Optional (absent or `null`): the argv that reverses one run. |
| `actions` | object | Instead of the four keys above: the named actions, below. |
| `app` | object | Optional: the Dock app's names, icons and help line, below. |
| `record` | object | Optional: where a run's record file is, below. |
| `tracks` | object | Optional: where each track's fields are in that record, below. |
| `settings` | list | Optional: the tool's declared settings, under "Settings" below. |
| `collapsed_groups` | list of strings | Optional: settings groups that open collapsed. |

Any other key, or a missing one, is refused with a message naming it. A manifest with the
four command keys reads them as two actions: `command`, `timeout_seconds` and `summary` as
`run`, labeled `Run`, and `undo` (when present) as `undo`, labeled `Undo`, under the same
time limit and with no summary pattern, so its summary is `finished` or `failed`.

**Null.** An optional key whose value is `null` reads exactly as that key left out, the
same rule everywhere: the top-level `undo`, `actions`, `app`, `record`, `tracks`, `settings` and
`collapsed_groups`; `accepts.expand`; an
action's `progress`, `stop`, `confirm`, `offer_when`, `record`, `tracks`, `symbol`,
`offered_on` and `pictures`; `offer_when`'s `reason` and `because`; a summary's `defaults`; `stop`'s `signal` and `grace_seconds`; and `app.menu_icon`. So
`"undo": null` beside `actions` is no clash, and `"actions": null` leaves the command keys
to name the run.

**Accepts.** A dropped folder is an item when `folders` is true. A dropped file is an item
when its name ends with one of `extensions`, compared without regard to case; each
extension is written lowercase with its leading dot, ends in a character that is not a
dot, holds no whitespace, and may hold more than one dot (`.tar.gz`). A manifest accepting neither folders nor any extension is refused.

**Expand.** With `"expand": true` a dropped folder is only a container: it queues one job
for each regular file directly inside it that `extensions` takes, sorted by name, hidden
names and subfolders skipped (the queue's rules are in "What a drop queues" in
[dock_kit.md](dock_kit.md)). It needs `"folders": true` and at least one extension, and
either lack is refused, as is a value that is not true or false. Left out, `null` or
false, a dropped folder is one item as before, and `dock-app.json` carries `expand` only
when it is true.

**Commands.** `command` and `undo` hold `{item}` exactly once, standing for the dropped
item, and `{python}` at most once, standing for the interpreter the caller names. Each is a
whole argv part: `--album={item}` is refused. A part starting `./` or `../` is resolved
against the manifest's own folder, so a tool names its script relative to its manifest
and survives a move. Any other part is passed unchanged.

**Settings.** A command may also hold `{settings}`, at most once and as a whole argv part,
where the kit puts the declared settings' argv parts; see "Settings" below.

**Named actions.** `actions` maps each action's name (`[a-z][a-z0-9-]{0,31}`) to an
object; `run` is required, and is what a drop runs. The actions are read `run` first, then
in the order the JSON gives them, which is the order of the app's buttons. Each action
holds `label` (its button's text), `command`, `timeout_seconds` and `summary`, with the
rules above, and optionally:

| Key | Meaning |
| --- | --- |
| `progress` | `pattern` and `template`: each stdout line `pattern` matches fills `template` (the summary's field rules) as the running text; the last match wins. When `pattern` names groups `done` and `total` (`^track (?P<done>\\d+) of (?P<total>\\d+)$`), each capturing one to nine ASCII digits with `total` above 0 and `done` no more than it, the app's strip also draws a bar under the running job from those two groups; the text is never read back for it. |
| `stop` | `signal` (`SIGINT` or `SIGTERM`, the default) and `grace_seconds` (positive, finite, no more than `timeout_seconds`): the signal a stop sends first, and how long the action is given before it is killed. Without one, `SIGTERM` and 30 seconds, cut to the time limit. |
| `confirm` | The text shown before the action runs; its one field is `{item_name}`, and a literal brace is written doubled. |
| `offered_on` | 1 to 32 names of actions in this manifest, none twice: the action's button is offered on a finished row of any of them. Without one, `["run"]`: it is offered on `run` rows only. An unknown name is refused as `actions.<name>.offered_on[<i>] names no action: <name>`. |
| `offer_when` | `field` (a group or sum of the summary of every action in `offered_on`, so `run`'s without one: the rule reads the values of the row it is offered on, so a field is named alike in each) and `above` (a whole number, zero or more): the action is offered after a run whose `field` exceeds `above`. Optionally `reason`, one line of at most 200 characters: what the app's grayed button says on hover when the rule fails (`No track got lyrics in this run`); without one it says `Not offered for this run`. Optionally `because`, 1 to 8 objects of exactly `field`, `above` and `reason`, each with the rule's own shapes and the same summary rule as `field`: when the rule fails, the first whose `field` exceeds its `above` gives the hover reason instead, so a button grayed for two causes can name each. |
| `symbol` | The SF Symbol on the action's button in the app's fixed row (`arrow.uturn.backward`): at most 64 characters, lowercase letters, digits and dots only, starting with a letter or digit, so `.` and `..` are refused. Without one the button shows `circle`. |
| `record` | The top-level `record`'s shape, below, for an action whose run keeps a record of its own, which the top-level rule does not find: this action's runs take theirs from this rule. Refusals name it, as `actions.sync.record.pattern`. |
| `tracks` | The top-level `tracks`'s shape, below: how this action's own record is read. The status document lists it beside the action, and the app reads a job's record through its action's `tracks` when it has one. |
| `pictures` | 1 to 6 images the window shows beside the item's current cover on this action's finished rows, each with another action's button under it; see below. |

`offered_on`, `offer_when.field` with its causes, and each picture's action name other
actions, so they are checked once every action is read: an action can name one written
after it.

Each of an action's `pictures` holds exactly:

| Key | Meaning |
| --- | --- |
| `label` | The caption over the picture: one line of at most 40 characters. |
| `files` | 1 to 8 paths relative to the item, tried in order; the first that exists wins. Each is `/`-separated parts of `[A-Za-z0-9._-]`, none empty, `.` or `..` (so no leading, doubled or trailing `/`), at most 256 characters. |
| `action` | The action whose button sits under the picture: declared in this manifest, not `run`, not the action declaring the picture, and with that action in its `offered_on`, so its button can be offered on the row. The window draws a pictured action's button under its picture alone, so every action its `offered_on` lists must declare a picture of it: one that does not is refused as `actions.<action>.offered_on names <name>, which declares no picture of <action>`. |

**Interpreter roles.** A command may hold `{python:<role>}` in place of `{python}`, where
`<role>` matches the action name's rule: the interpreter the caller names for that role,
such as a tool's separate environment. Either form is a whole argv part, at most one per
command; `{python:}` and `x{python:sync}` are refused. A part that merely starts with the
word, such as `{pythonista}`, is passed unchanged.

**App.** `app` holds `display_name` (the bundle's name and the window's title: one path
part, with no `:`, no control character and no format character such as a right-to-left
override), `icon` and `small_icon` (the full-detail and small-size drawings), optionally
`menu_icon`, `cover`, and `choose_label` (the title of the window's Choose button, which
opens an Open panel whose picks are queued as a drop: one short line, bounded by
`MAX_CHOOSE_LABEL` in `dk_view_spec`, with no line break, control character, or format
character; without it the button keeps the kit's own title), and
`help_line` (the window's fixed help text). Each icon path resolves
against the manifest's folder, symlinks followed, must stay inside it, and must be a
file; the icon kept is the resolved target. A symlink loop or a name too long is refused
either way: an interpreter before 3.13 raises while resolving it, and the refusal names
only the error's type; a later one resolves it, and it is refused as not a file. With an
`app`, the manifest's `name` must match `[A-Za-z][A-Za-z0-9-]{0,63}`, since it becomes
part of a bundle id and a URL scheme, and a URL scheme starts with a letter.

`cover` says where the window finds an item's cover picture:

| Key | Meaning |
| --- | --- |
| `files` | 1 to 16 plain file names (no `/`, not `.` or `..`), looked for in the item's folder without regard to case; the first listed that exists wins. |
| `embedded` | `true` or `false`: whether the first track's embedded picture is tried after the files. |

**Record.** `record` holds `pattern`, a regular expression with exactly one group, named
`dir`, that finds the run's record folder (relative to the item) in its stdout, and `file`,
one plain file name inside that folder. It is every action's rule but one that names its
own `record`, whose own rule wins; `tracks` is read the same way.

A `record` may also hold `under_setting`, the key of a declared `folder` setting (below):
the record folder is then relative to that setting's value instead of the item. The
drainer keeps the folder's real path (symlinks resolved) beside the record path as the
run's `record_base`, and the record path itself stays relative. That the record file,
once resolved (symlinks included), stays inside that folder is checked where the file is
opened, by the app. The setting must be `required`: left blank, the record would be read
under the item, where the tool did not write it. A key no setting declares is refused as
`record.under_setting names no setting: <key>`, one naming another kind as
`record.under_setting names a <kind> setting, not a folder: <key>`, and one naming a folder
that is not required as `record.under_setting names a setting that is not required: <key>`
(an action's own as `actions.<name>.record.under_setting ...`). Left out or `null`, the record
is the item's, as before.

**Tracks.** `tracks` says where, in that record's JSON, the window finds each track. Every
key in the first table is required, and the lists may be empty; the three in the second
are optional, and a section without them loads as before. Each path is dotted names of
`[A-Za-z_][A-Za-z0-9_]*` parts, read inside one track unless noted:

| Key | Meaning |
| --- | --- |
| `schema` | `field` (a path in the record) and `equals` (a whole number): the record format the window reads. |
| `list` | The path in the record of the list of tracks. |
| `name` | The track's name. |
| `outcome` | The track's outcome value. |
| `unreached` | A field that is `null` while the track is not reached. |
| `details` | `[title, path]` pairs, one per column. |
| `look_if_nonempty` | Paths whose non-empty list marks the track for a look. |
| `outcomes` | Each outcome value's tone: `done`, `quiet` or `look`. |

| Optional key | Meaning |
| --- | --- |
| `overrides` | At most 8 objects of `path`, `equals` (a string), `outcome` and `tone`. The first whose `path` holds a string equal to `equals` sets the outcome shown and its tone, ahead of `outcomes` and `look_if_nonempty`. |
| `reasons` | At most 8 objects of `path` and `text`. A `path` reaching an object gives one line; a list of objects, one line per entry. `text` is one line of at most 200 characters, and its only placeholders are `{name}`, `name` matching `[a-z_][a-z0-9_]*`, each filled from that key of the object; a missing key or a value that is not a string, number, or boolean fills as `unavailable`. |
| `notes` | Outcome value to one line of at most 200 characters, at most 32 entries. |

Reason and note lines are shown only on a row whose tone is `look`. For example, an
interrupted track whose record says `"exc_type": "KeyboardInterrupt"` under `after.error`
can be shown as `stopped`, in the `quiet` tone, rather than as an error:

```json
"overrides": [{"path": "after.error.exc_type", "equals": "KeyboardInterrupt", "outcome": "stopped", "tone": "quiet"}],
"reasons": [{"path": "after.error", "text": "failed at {stage}: {message}"}],
"notes": {"not found": "no source had this track"}
```

**Summary.** A run's stdout is read line by line; the last line `pattern` (a Python regular
expression) matches fills `template`. A field names one of the pattern's named groups, or a
`sums` entry: a derived field holding the whole-number total of the groups it lists. A sum
may not reuse a group's name. `defaults`, optional, maps a pattern group to the text it
reads as when it took no part in the matching line, such as `{"timed": "0"}`; a sum adds
that text too. It serves a tool whose count line leaves out a count that is zero: the
pattern matches the line with or without the count, and the default stands in for the
missing one. Each key must be a pattern group (not a sum) and each value a string. A
group that took no part and has no default reads as empty text. A group or sum named `look` is
what the Dock app's badge counts (`dock_kit.md`, History). A template field takes one
of two forms:

| Field | Renders |
| --- | --- |
| `{name}` | The value itself, such as `3`. |
| `{name:singular\|plural}` | The word `singular` when the value is the number 1, else `plural` (text that is no number included); never the number. |

Both words are non-empty and hold no `{`, `}`, `|` or `:`. Any other format spec, a
conversion (`!r`), or an attribute or index field (`{name.real}`, `{name[0]}`) is refused
when the manifest loads. Literal braces are written doubled, `{{` and `}}`.

When the run exits non-zero, `, exit N` is appended. With no matching line, or a summed
group that is not a whole number, the summary is `finished (exit 0)` for a run that exits
0. For one that exits non-zero it is `failed: <reason>`, where the reason is the last
non-blank line the tool wrote to stderr, with every occurrence of the item's full path cut
to the item's name, since a full path names the home folder; with no such line it is
`failed (exit N)`. A run that printed a matching line keeps its counts, `, exit N`
appended, whatever its stderr says.

An example in the legacy single-command shape, for a tool that prints a counts line such as
`written 3 · skipped 1 · errors 0`:

```json
{
  "name": "example-tool",
  "action_title": "Process with example-tool",
  "accepts": {"folders": true, "extensions": []},
  "command": ["{python}", "./example_tool.py", "--path", "{item}"],
  "timeout_seconds": 600,
  "summary": {
    "pattern": "^written (?P<written>\\d+) · skipped (?P<skipped>\\d+) · errors (?P<errors>\\d+)",
    "sums": {"look": ["skipped", "errors"]},
    "template": "{written} written, {look} {look:needs|need} a look"
  }
}
```

`samples/manifest.json` is the same tool with named actions: a `run` that passes
`--progress` and reads `step N of M` lines as its progress, an `undo` with a
confirmation, and the `record` and `tracks` sections for the record the tool writes.

## Settings

A manifest may declare the settings its tool takes, so the Dock app's Settings window
offers a field for each and the kit adds the set values to the tool's argv. The top-level
`settings` is a list of 1 to 64 objects, each holding:

| Key | Meaning |
| --- | --- |
| `key` | `[a-z][a-z0-9_]{0,39}`, no two alike: the value's key in the values file. |
| `label` | The field's label: one line of at most 80 characters. |
| `group` | The title of the group the field sits in: one line of at most 60 characters. Groups appear in the order their first setting does. |
| `kind` | `switch`, `choice`, `number`, `folder` or `text`. |
| `args` | How a set value becomes argv, by kind, below. |
| `choices` | A `choice` only, and required there: 1 to 32 distinct words of `[A-Za-z0-9._:+-]{1,40}`. |
| `min`, `max` | A `number` only: inclusive finite bounds, `min` no higher than `max`. |
| `integer` | A `number` only: true when only whole numbers pass. |
| `pattern` | A `text` only: a regular expression the whole value must match. |
| `default_hint` | Optional: the gray text a blank field shows, one line. Display only. |
| `required` | Optional, not on a `switch`: true when a blank value fails the job instead of passing no argv. |

A key that belongs to another kind is refused as `settings[<i>].<key> is only for a <kind>
setting`. `args` takes exactly one shape per kind, each flag or option matching
`--[a-z0-9][a-z0-9-]*`:

| Kind | `args` | The argv a set value adds |
| --- | --- | --- |
| `switch` | `{"flag": "--link"}` | The flag when on; nothing when off. |
| `choice` | `{"map": {"auto": [], "on": ["--scene"], "off": ["--no-scene"]}}` | That choice's own parts: 0 to 4 flags or argv-safe words. The map names every choice exactly once. |
| `number`, `folder`, `text` | `{"option": "--crf"}` | The option, then the value as one whole part (`--crf 23`). A whole number prints without a fraction. |

**Blank means the tool's default.** A setting left blank (no value, `null` or `""`) adds
no argv parts, so the tool's own default applies. The manifest never restates a default
value: `default_hint` only shows it, and the tool keeps a test that the hint matches.

**`{settings}`.** A command holds `{settings}` at most once, as a whole argv part; the kit
puts every set value's parts there, in declaration order, each value one whole part, never
joined to its option or into a shell string. A manifest that declares settings must hold
it in its `run` command (`actions.run.command must hold {settings} when settings are
declared`), and other actions may hold it too; a manifest that declares none may hold it
nowhere (`<label>: {settings} needs declared settings`).

`collapsed_groups` lists group titles the window opens collapsed; each must be a declared
group's (`collapsed_groups names no group: <title!r>`, the title quoted).

**The values.** The app stores them in its state folder as `tool-settings.json`, beside
its own `app-settings.json`, never in the sealed `dock-app.json`:
`{"schema": 1, "values": {"<key>": <value>, ...}}`, written atomically, mode 0600, keys
sorted. A switch's value is true or false, a choice's, folder's or text's a string, and a
number's a JSON number. A key no setting declares is ignored, so removing a setting never
fails a job. Each value is checked against its declaration: a choice it lists, a number
in bounds (and whole when `integer`), a folder that is a full path to a folder that
exists, a text value of one line that matches `pattern`, and a value present when
`required`.
