# XUnity Realtime Translator

Game-independent XUnity.AutoTranslator endpoint with a configuration switch
between Alibaba Cloud Qwen-MT and any OpenAI-compatible Chat Completions API.

The single endpoint ID is `RealtimeTranslate`. Set
`[RealtimeTranslator] Provider=QwenMT` or `Provider=OpenAICompatible`; provider
credentials remain in `[QwenMT]` and `[OpenAICompatible]`.

- Qwen-MT uses native `translation_options`, including matched terminology.
- The OpenAI-compatible provider sends standard `model`, `messages`,
  `temperature`, `max_tokens`, and `stream` fields. `UseJsonMode=true` also
  sends `response_format={"type":"json_object"}`. No vendor-specific request
  fields are added. The source is sent as a data field and only the structured
  `translation` value is accepted.
- Neither provider receives chat history.
- Existing `[DeepSeekV4]` settings and `Provider=DeepSeekV4` are accepted as
  legacy aliases; the configurator migrates them to `[OpenAICompatible]`
  without changing the URL, model, or API key.
- Runtime concurrency is configurable from 1 to 1024.
- Failed realtime requests use bounded exponential-backoff retries. `MaxRetries`
  defaults to 10 and only transient transport/API failures or recoverable model
  output failures are retried; authentication and content-policy failures stop
  immediately.
- `MaxConsecutiveErrors` raises XUnity's fixed five-error endpoint shutdown
  threshold and defaults to 1024 without disabling the other spam protections.
- The configured concurrency is applied to the provider's current HTTP
  `ServicePoint` before every request and to the process default used for newly
  recreated service points. This prevents Mono from silently returning an idle
  provider connection pool to its default limit of two.
- Glossary matching first uses exact source containment, then uses FuzzySharp
  partial-ratio scoring between each glossary source and the full current
  sentence. Fuzzy matching only selects candidate glossary entries; the
  original `source` and fixed `target` from the glossary are sent unchanged.
- Glossary reloads publish immutable snapshots atomically; active lookups keep
  using their current snapshot without holding the reload lock.

Point `XUnityReferencesDir` to a directory containing
`XUnity.AutoTranslator.Plugin.Core.dll` and `Newtonsoft.Json.dll`:

```powershell
dotnet build .\XUnity.RealtimeTranslator\XUnity.RealtimeTranslator.csproj -c Release `
  -p:XUnityReferencesDir=C:\path\to\Managed
```

The glossary defaults to `AutoTranslator/QwenMTTerminology.json` for backwards
compatibility. Language codes come from XUnity unless `SourceLanguage` or
`TargetLanguage` is set in `[RealtimeTranslator]`.
