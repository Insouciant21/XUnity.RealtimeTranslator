# XUnity Realtime Translator

Source code for a realtime XUnity.AutoTranslator endpoint and its reusable
desktop configurator. Runtime game files, API credentials, translation caches,
logs, saves, and per-game profiles are intentionally kept outside this Git
repository.

## Layout

- `XUnity.RealtimeTranslator`: realtime translation endpoint with native
  Qwen-MT and generic OpenAI-compatible providers.
- `XUnity.RealtimeTranslator.Tests`: endpoint smoke and concurrency tests.
- `XUnity.RealtimeTranslator.Configurator`: Python bridge, React frontend,
  terminology extraction, and cache alignment tools.
- `启动XUnity实时翻译配置器.cmd`: Windows launcher when this repository is kept
  directly below a game directory.

## Verify

From the repository root:

```powershell
$managed = 'C:\path\to\Game_Data\Managed'
dotnet build '.\XUnity.RealtimeTranslator\XUnity.RealtimeTranslator.csproj' -c Release "-p:XUnityReferencesDir=$managed"
dotnet build '.\XUnity.RealtimeTranslator.Tests\XUnity.RealtimeTranslator.Tests.csproj' -c Release
& '.\XUnity.RealtimeTranslator.Tests\bin\Release\net472\XUnity.RealtimeTranslator.Tests.exe'
py -3 -m unittest discover -s '.\XUnity.RealtimeTranslator.Configurator\tests' -v
pnpm --dir '.\XUnity.RealtimeTranslator.Configurator\frontend' build
```
