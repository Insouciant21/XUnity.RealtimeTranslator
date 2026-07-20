# XUnity Realtime Translator Configurator

A reusable local configurator for XUnity.AutoTranslator games. The React
frontend edits the selected game's XUnity settings through a Python
standard-library bridge; the production build does not require Node.js.

Start it against any game directory:

```powershell
pyw -3 .\XUnity.RealtimeTranslator.Configurator\configurator.py --game-root C:\Games\ExampleGame
```

When the repository is directly below the game directory, `--game-root` may be
omitted. The launcher in the repository root uses that layout.

## Runtime Profile

Game-specific names, executable discovery, background, terminology style, and
alignment guidance belong in the untracked runtime file
`AutoTranslator/ConfiguratorProfile.json` under the selected game root. Without
that file, the configurator uses generic defaults and discovers the main Unity
executable from its matching `*_Data` directory.

Example profile:

```json
{
  "displayName": "Example Game",
  "executableName": "ExampleGame.exe",
  "patchShortcutPattern": "*Patch and Run*.lnk",
  "terminologyLanguagePolicy": "auto",
  "domainPrompt": "Use concise fantasy-adventure dialogue and stable UI terminology.",
  "terminologyExtractionInstructions": "Treat guild ranks and named artifacts as reusable terms.",
  "terminologyTranslationInstructions": "Keep related character names phonetically consistent.",
  "alignmentInstructions": "Preserve the established formal register for royal dialogue."
}
```

An explicit profile can also be selected with `--profile`; a relative path is
resolved from `--game-root`.

## Behavior

The configurator keeps XUnity on the single `RealtimeTranslate` endpoint and
switches its runtime provider with `[RealtimeTranslator] Provider=QwenMT` or
`Provider=OpenAICompatible`. Credentials and model parameters remain provider-local;
concurrency, retry policy, language, domain guidance, and terminology are
shared.

Terminology extraction reads only a user-uploaded TXT file or an explicitly
selected local TXT path. Its `auto`, `ja`, and `generic` language policies are
selectable in the UI or defaulted by `terminologyLanguagePolicy` in the runtime
profile. It collects reusable terms by category, uses nearby
and fuzzy context for disambiguation, translates dependency layers in order,
and enforces already-established nested term spellings while constructing new
terminology entries.

Translation-cache alignment first creates a timestamped local backup. It then
finds cache entries that miss enabled glossary targets or contain known format
artifacts and asks the configured model for reviewable revisions. Applying a
revision verifies that the original line has not changed and preserves the
cache encoding, Unity rich-text tags, placeholders, escaped line breaks, and
line endings.

The realtime endpoint treats glossary entries as prompt constraints. Local
validation protects formatting and rejects model commentary or excessive
expansion, but it does not reject a translation solely because the model chose
a different term spelling.

The generic OpenAI-compatible path uses Chat Completions and can enable JSON
output per task. It sends no vendor-specific thinking parameter. Source text is
sent as data, prompts reject explanations and markdown, and no conversational
history is reused between translations. DeepSeek can be configured through
this path using its OpenAI-compatible endpoint. Qwen-MT keeps its native
translation options.

## Build And Test

```powershell
cd .\XUnity.RealtimeTranslator.Configurator\frontend
pnpm install
pnpm build
pnpm ui-check

cd ..\..
py -3 -m unittest discover -s .\XUnity.RealtimeTranslator.Configurator\tests -v
```

The frontend production output is written to
`XUnity.RealtimeTranslator.Configurator/web` and served by `configurator.py`.

References:

- [XUnity.AutoTranslator endpoint contract](https://github.com/bbepis/XUnity.AutoTranslator/blob/master/README.md)
- [Alibaba Cloud Qwen-MT](https://help.aliyun.com/en/model-studio/machine-translation)
- [DeepSeek JSON Output](https://api-docs.deepseek.com/zh-cn/guides/json_mode)
