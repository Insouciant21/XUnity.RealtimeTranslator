using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Net;
using System.Threading;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using XUnity.AutoTranslator.Plugin.Core.Endpoints;
using XUnity.AutoTranslator.Plugin.Core.Web;

namespace XUnity.RealtimeTranslator
{
   public sealed class RealtimeEndpoint : ITranslateEndpoint
   {
      private const string SharedSection = "RealtimeTranslator";
      private const string QwenSection = "QwenMT";
      private const string OpenAICompatibleSection = "OpenAICompatible";
      private const string LegacyDeepSeekSection = "DeepSeekV4";

      private TranslationProvider _provider;
      private string[] _apiKeys;
      private int _currentApiKey = -1;
      private string _requestUrl;
      private Uri _requestUri;
      private string _model;
      private string _sourceLanguage;
      private string _targetLanguage;
      private string _domainPrompt;
      private float _temperature;
      private int _maxTokens;
      private int _seed;
      private int _maxConcurrency = 4;
      private int _maxRetries = RetryPolicy.DefaultMaxRetries;
      private int _maxConsecutiveErrors = RetryPolicy.DefaultMaxConsecutiveErrors;
      private int _maxTermsPerRequest;
      private bool _useTerminology;
      private bool _useJsonMode;
      private TerminologyStore _terminology;
      private LlmRequestLogger _requestLogger;

      public string Id { get { return "RealtimeTranslate"; } }

      public string FriendlyName { get { return "Realtime Translator (Qwen-MT / OpenAI-compatible)"; } }

      public int MaxConcurrency { get { return _maxConcurrency; } }

      public int MaxTranslationsPerRequest { get { return 1; } }

      public void Initialize(IInitializationContext context)
      {
         ConsoleEncoding.ConfigureUtf8IfAvailable();

         _provider = ParseProvider(context.GetOrCreateSetting(SharedSection, "Provider", "QwenMT"));
         string providerSection = _provider == TranslationProvider.QwenMt
            ? QwenSection
            : OpenAICompatibleSection;
         string apiKeySetting;
         if (_provider == TranslationProvider.QwenMt)
         {
            apiKeySetting = context.GetOrCreateSetting(QwenSection, "APIKey", "");
            _model = context.GetOrCreateSetting(QwenSection, "Model", "qwen-mt-flash").Trim();
            _requestUrl = NormalizeRequestUrl(context.GetOrCreateSetting(
               QwenSection,
               "BaseUrl",
               "https://dashscope.aliyuncs.com/compatible-mode/v1"));
            _temperature = Clamp(context.GetOrCreateSetting(QwenSection, "Temperature", 0.1f), 0.0f, 1.99f);
            _maxTokens = Clamp(context.GetOrCreateSetting(QwenSection, "MaxTokens", 2048), 64, 8192);
            _useJsonMode = false;
         }
         else
         {
            apiKeySetting = GetOpenAICompatibleSetting(context, "APIKey", "");
            _model = GetOpenAICompatibleSetting(context, "Model", "");
            string baseUrl = GetOpenAICompatibleSetting(context, "BaseUrl", "");
            if (_model.Length == 0)
            {
               throw new EndpointInitializationException(
                  OpenAICompatibleSection + " requires a model name.");
            }
            if (baseUrl.Length == 0)
            {
               throw new EndpointInitializationException(
                  OpenAICompatibleSection + " requires a BaseUrl.");
            }
            _requestUrl = NormalizeRequestUrl(baseUrl);
            _temperature = Clamp(ParseFloatSetting(
               GetOpenAICompatibleSetting(context, "Temperature", "0.2"),
               0.2f), 0.0f, 2.0f);
            _maxTokens = Clamp(ParseIntSetting(
               GetOpenAICompatibleSetting(context, "MaxTokens", "2048"),
               2048), 64, 8192);
            _useJsonMode = ParseBoolSetting(
               GetOpenAICompatibleSetting(context, "UseJsonMode", "true"),
               true);
         }

         _apiKeys = SplitApiKeys(apiKeySetting);
         if (_apiKeys.Length == 0)
         {
            throw new EndpointInitializationException(providerSection + " requires an API key.");
         }

         _seed = Math.Max(0, context.GetOrCreateSetting(QwenSection, "Seed", 42));

         string configuredSource = context.GetOrCreateSetting(SharedSection, "SourceLanguage", "").Trim();
         string configuredTarget = context.GetOrCreateSetting(SharedSection, "TargetLanguage", "").Trim();
         _sourceLanguage = configuredSource.Length > 0
            ? configuredSource
            : NormalizeLanguage(context.SourceLanguage, true);
         _targetLanguage = configuredTarget.Length > 0
            ? configuredTarget
            : NormalizeLanguage(context.DestinationLanguage, false);
         _domainPrompt = context.GetOrCreateSetting(SharedSection, "DomainPrompt", "").Trim();
         _maxConcurrency = Clamp(context.GetOrCreateSetting(SharedSection, "MaxConcurrency", 4), 1, 1024);
         _maxRetries = Clamp(
            context.GetOrCreateSetting(SharedSection, "MaxRetries", RetryPolicy.DefaultMaxRetries),
            0,
            RetryPolicy.MaximumMaxRetries);
         _maxConsecutiveErrors = Clamp(
            context.GetOrCreateSetting(
               SharedSection,
               "MaxConsecutiveErrors",
               RetryPolicy.DefaultMaxConsecutiveErrors),
            RetryPolicy.MinimumMaxConsecutiveErrors,
            RetryPolicy.MaximumMaxConsecutiveErrors);
         _maxTermsPerRequest = Clamp(context.GetOrCreateSetting(SharedSection, "MaxTermsPerRequest", 64), 0, 256);
         _useTerminology = context.GetOrCreateSetting(SharedSection, "UseTerminology", true);
         bool debugLogging = context.GetOrCreateSetting(SharedSection, "DebugLogging", false);
         _requestLogger = debugLogging
            ? new LlmRequestLogger(ResolvePath("AutoTranslator\\Logs\\llm.log"))
            : null;

         float delay = Clamp(context.GetOrCreateSetting(SharedSection, "TranslationDelaySeconds", 0.1f), 0.1f, 10.0f);
         context.SetTranslationDelay(delay);
         if (context.GetOrCreateSetting(SharedSection, "DisableSpamChecks", false))
         {
            context.DisableSpamChecks();
         }

         string terminologyFile = context.GetOrCreateSetting(
            SharedSection,
            "TerminologyFile",
            "AutoTranslator\\QwenMTTerminology.json");
         string legacyTerminology = context.GetOrCreateSetting(SharedSection, "Terminology", "");
         _terminology = new TerminologyStore(ResolvePath(terminologyFile), legacyTerminology);

         if (!Uri.TryCreate(_requestUrl, UriKind.Absolute, out _requestUri)
            || (_requestUri.Scheme != Uri.UriSchemeHttps && _requestUri.Scheme != Uri.UriSchemeHttp))
         {
            throw new EndpointInitializationException(providerSection + " BaseUrl must use HTTP or HTTPS.");
         }

         HttpConnectionLimiter.Configure(_requestUri, _maxConcurrency);
         ConfigureXUnityErrorLimit(_maxConsecutiveErrors);
      }

      public IEnumerator Translate(ITranslationContext context)
      {
         IList<TermEntry> matchedTerms = FindMatchedTerms(context.UntranslatedText);
         JObject body = _provider == TranslationProvider.QwenMt
            ? BuildQwenRequest(context.UntranslatedText, matchedTerms)
            : OpenAICompatibleProtocol.BuildRequest(
               _model,
               _sourceLanguage,
               _targetLanguage,
               context.UntranslatedText,
               _domainPrompt,
               matchedTerms,
               _temperature,
               _maxTokens,
               _useJsonMode);
         string requestBody = body.ToString(Formatting.None);
         int maxAttempts = _maxRetries + 1;
         string translationId = Guid.NewGuid().ToString("N");

         for (int attempt = 1; attempt <= maxAttempts; attempt++)
         {
            Stopwatch stopwatch = Stopwatch.StartNew();
            if (_requestLogger != null)
            {
               _requestLogger.WriteRequest(
                  translationId,
                  _provider.ToString(),
                  _requestUrl,
                  requestBody,
                  attempt,
                  maxAttempts);
            }

            AttemptResult result = null;
            XUnityWebResponse response = null;
            try
            {
               HttpConnectionLimiter.Configure(_requestUri, _maxConcurrency);
               XUnityWebRequest request = CreateRequest(requestBody);
               XUnityWebClient client = new XUnityWebClient();
               response = client.Send(request);
            }
            catch (Exception ex)
            {
               result = AttemptResult.Failed(
                  "Error occurred while sending the realtime translation request.",
                  ex,
                  true);
            }

            if (result == null)
            {
               IEnumerator iterator = null;
               if (response != null)
               {
                  try
                  {
                     iterator = response.GetSupportedEnumerator();
                  }
                  catch (Exception ex)
                  {
                     result = AttemptResult.Failed(
                        "Error occurred while receiving the realtime translation response.",
                        ex,
                        true);
                  }
               }

               while (result == null && iterator != null)
               {
                  bool hasNext;
                  object current = null;
                  try
                  {
                     hasNext = iterator.MoveNext();
                     if (hasNext) current = iterator.Current;
                  }
                  catch (Exception ex)
                  {
                     result = AttemptResult.Failed(
                        "Error occurred while receiving the realtime translation response.",
                        ex,
                        true);
                     break;
                  }

                  if (!hasNext) break;
                  yield return current;
               }

               if (result == null)
               {
                  try
                  {
                     result = InspectResponse(context.UntranslatedText, matchedTerms, response);
                  }
                  catch (Exception ex)
                  {
                     result = AttemptResult.Failed(
                        "Error occurred while inspecting the realtime translation response.",
                        ex,
                        true);
                  }
               }
            }

            stopwatch.Stop();
            bool willRetry = !result.Success && result.Retryable && attempt < maxAttempts;
            if (_requestLogger != null)
            {
               _requestLogger.WriteResult(
                  translationId,
                  _provider.ToString(),
                  _requestUrl,
                  attempt,
                  maxAttempts,
                  stopwatch.ElapsedMilliseconds,
                  result.Success,
                  result.Retryable,
                  willRetry,
                  GetResponseStatusCode(response),
                  response != null && response.IsTimedOut,
                  result.Error,
                  result.Exception == null ? null : result.Exception.ToString(),
                  response == null ? null : response.Data,
                  result.Translation);
            }

            if (result.Success)
            {
               context.Complete(result.Translation);
               yield break;
            }

            if (!result.Retryable || attempt >= maxAttempts)
            {
               string message = "Realtime translation failed after "
                  + attempt
                  + " attempt"
                  + (attempt == 1 ? string.Empty : "s")
                  + ": "
                  + result.Error;
               if (result.Exception != null) context.Fail(message, result.Exception);
               else context.Fail(message);
               yield break;
            }

            TimeSpan delay = RetryPolicy.GetDelay(attempt, Interlocked.Increment(ref _retrySequence));
            DateTime resumeAt = DateTime.UtcNow.Add(delay);
            while (DateTime.UtcNow < resumeAt) yield return null;
         }
      }

      private static int _retrySequence;

      private XUnityWebRequest CreateRequest(string requestBody)
      {
         XUnityWebRequest request = new XUnityWebRequest("POST", _requestUrl, requestBody);
         request.Headers[HttpRequestHeader.Authorization] = "Bearer " + GetNextApiKey();
         request.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
         request.Headers[HttpRequestHeader.Accept] = "application/json";
         request.Headers[HttpRequestHeader.UserAgent] = "XUnity-RealtimeTranslator/1.0";
         return request;
      }

      private AttemptResult InspectResponse(
         string source,
         IList<TermEntry> matchedTerms,
         XUnityWebResponse response)
      {
         if (response == null)
         {
            return AttemptResult.Failed("The realtime translation provider returned no response.", null, true);
         }
         if (response.IsTimedOut)
         {
            return AttemptResult.Failed("The realtime translation request timed out.", null, true);
         }
         if (response.Error != null)
         {
            HttpStatusCode? status = GetErrorStatus(response.Error);
            bool retryable = !status.HasValue || RetryPolicy.IsRetryableStatus(status.Value);
            string statusText = status.HasValue ? " HTTP " + (int)status.Value + "." : string.Empty;
            return AttemptResult.Failed(
               "The realtime translation request failed." + statusText,
               response.Error,
               retryable);
         }
         if (response.Data == null)
         {
            return AttemptResult.Failed("The realtime translation provider returned no data.", null, true);
         }
         if ((int)response.Code >= 400)
         {
            return AttemptResult.Failed(
               "The realtime translation provider returned HTTP " + (int)response.Code + ".",
               null,
               RetryPolicy.IsRetryableStatus(response.Code));
         }

         try
         {
            JObject payload = JObject.Parse(response.Data);
            JToken error = payload["error"];
            if (error != null)
            {
               string message = (string)error["message"] ?? error.ToString(Formatting.None);
               string code = (string)error["code"] ?? string.Empty;
               return AttemptResult.Failed(
                  "Realtime translation API error: " + message,
                  null,
                  RetryPolicy.IsRetryableApiError(code));
            }

            JToken content = payload.SelectToken("choices[0].message.content");
            if (content == null || content.Type == JTokenType.Null || string.IsNullOrEmpty((string)content))
            {
               return AttemptResult.Failed(
                  "The realtime translation provider returned an empty translation.",
                  null,
                  true);
            }

            string translation = (string)content;
            if (_provider == TranslationProvider.OpenAICompatible)
            {
               translation = OpenAICompatibleProtocol.ExtractTranslation(translation);
            }
            translation = TranslationPolicy.Normalize(source, translation);
            string violation = TranslationPolicy.FindViolation(source, translation, matchedTerms);
            if (violation != null)
            {
               return AttemptResult.Failed(
                  "Realtime translation rejected: " + violation + ".",
                  null,
                  true);
            }
            return AttemptResult.Completed(translation);
         }
         catch (JsonException ex)
         {
            return AttemptResult.Failed(
               "The realtime translation provider returned invalid JSON.",
               ex,
               true);
         }
      }

      private JObject BuildQwenRequest(string text, IList<TermEntry> matchedTerms)
      {
         JObject options = new JObject();
         options["source_lang"] = _sourceLanguage;
         options["target_lang"] = _targetLanguage;
         options["domains"] = _domainPrompt.Length > 0
            ? _domainPrompt + " " + TranslationPolicy.RichTextSemanticGuidance
            : TranslationPolicy.RichTextSemanticGuidance;
         if (matchedTerms.Count > 0) options["terms"] = BuildTermsArray(matchedTerms);

         JObject body = CreateBaseRequest(text);
         body["translation_options"] = options;
         body["temperature"] = _temperature;
         body["max_tokens"] = _maxTokens;
         body["seed"] = _seed;
         body["stream"] = false;
         return body;
      }

      private JObject CreateBaseRequest(string text)
      {
         JObject message = new JObject();
         message["role"] = "user";
         message["content"] = text;

         JObject body = new JObject();
         body["model"] = _model;
         body["messages"] = new JArray(message);
         return body;
      }

      private IList<TermEntry> FindMatchedTerms(string text)
      {
         if (!_useTerminology || _maxTermsPerRequest <= 0) return new List<TermEntry>();
         return _terminology.FindMatches(text, _maxTermsPerRequest);
      }

      private static JArray BuildTermsArray(IList<TermEntry> matchedTerms)
      {
         JArray terms = new JArray();
         for (int i = 0; i < matchedTerms.Count; i++)
         {
            JObject term = new JObject();
            term["source"] = matchedTerms[i].Source;
            term["target"] = matchedTerms[i].Target;
            terms.Add(term);
         }
         return terms;
      }

      private string GetNextApiKey()
      {
         uint index = unchecked((uint)Interlocked.Increment(ref _currentApiKey));
         return _apiKeys[(int)(index % (uint)_apiKeys.Length)];
      }

      private static string[] SplitApiKeys(string value)
      {
         if (string.IsNullOrEmpty(value)) return new string[0];

         string[] raw = value.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries);
         List<string> keys = new List<string>();
         for (int i = 0; i < raw.Length; i++)
         {
            string key = raw[i].Trim();
            if (key.Length > 0) keys.Add(key);
         }
         return keys.ToArray();
      }

      private static TranslationProvider ParseProvider(string value)
      {
         string normalized = (value ?? string.Empty).Trim();
         if (normalized.Equals("QwenMT", StringComparison.OrdinalIgnoreCase)) return TranslationProvider.QwenMt;
         if (normalized.Equals("OpenAICompatible", StringComparison.OrdinalIgnoreCase)
            || normalized.Equals("DeepSeekV4", StringComparison.OrdinalIgnoreCase))
         {
            return TranslationProvider.OpenAICompatible;
         }
         throw new EndpointInitializationException(
            "RealtimeTranslator Provider must be QwenMT or OpenAICompatible.");
      }

      private static string GetOpenAICompatibleSetting(
         IInitializationContext context,
         string key,
         string fallback)
      {
         string value = context.GetOrCreateSetting(OpenAICompatibleSection, key, "").Trim();
         if (value.Length > 0) return value;
         return context.GetOrCreateSetting(LegacyDeepSeekSection, key, fallback).Trim();
      }

      private static float ParseFloatSetting(string value, float fallback)
      {
         float parsed;
         return float.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed)
            ? parsed
            : fallback;
      }

      private static int ParseIntSetting(string value, int fallback)
      {
         int parsed;
         return int.TryParse(value, NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed)
            ? parsed
            : fallback;
      }

      private static bool ParseBoolSetting(string value, bool fallback)
      {
         bool parsed;
         if (bool.TryParse(value, out parsed)) return parsed;
         if (value == "1") return true;
         if (value == "0") return false;
         return fallback;
      }

      private static string NormalizeRequestUrl(string baseUrl)
      {
         string value = (baseUrl ?? string.Empty).Trim().TrimEnd('/');
         if (value.EndsWith("/chat/completions", StringComparison.OrdinalIgnoreCase)) return value;
         return value + "/chat/completions";
      }

      private static string NormalizeLanguage(string language, bool allowAuto)
      {
         string value = (language ?? string.Empty).Trim().ToLowerInvariant().Replace('_', '-');
         if (allowAuto && value == "auto") return "auto";

         switch (value)
         {
            case "jp":
               return "ja";
            case "zh-cn":
            case "zh-hans":
            case "zh-sg":
               return "zh";
            case "zh-tw":
            case "zh-hant":
            case "zh-hk":
               return "zh_tw";
            case "kr":
               return "ko";
            default:
               if (value.Length == 0) return allowAuto ? "auto" : "zh";
               int regionSeparator = value.IndexOf('-');
               if (regionSeparator == 2) value = value.Substring(0, regionSeparator);
               return value;
         }
      }

      private static string ResolvePath(string configuredPath)
      {
         if (Path.IsPathRooted(configuredPath)) return configuredPath;
         return Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, configuredPath));
      }

      private static HttpStatusCode? GetErrorStatus(Exception exception)
      {
         WebException webException = exception as WebException;
         HttpWebResponse response = webException == null
            ? null
            : webException.Response as HttpWebResponse;
         return response == null ? (HttpStatusCode?)null : response.StatusCode;
      }

      private static int? GetResponseStatusCode(XUnityWebResponse response)
      {
         if (response == null) return null;

         int status = (int)response.Code;
         if (status > 0) return status;

         HttpStatusCode? errorStatus = response.Error == null
            ? (HttpStatusCode?)null
            : GetErrorStatus(response.Error);
         return errorStatus.HasValue ? (int?)errorStatus.Value : null;
      }

      private static void ConfigureXUnityErrorLimit(int maximum)
      {
         const string settingsTypeName = "XUnity.AutoTranslator.Plugin.Core.Configuration.Settings";
         try
         {
            Type settingsType = typeof(ITranslateEndpoint).Assembly.GetType(settingsTypeName, true);
            RuntimeFieldSetter.SetStaticInt(settingsType, "MaxErrors", maximum);
         }
         catch (Exception ex)
         {
            throw new EndpointInitializationException(
               "Unable to configure XUnity's consecutive-error limit.",
               ex);
         }
      }

      private static int Clamp(int value, int minimum, int maximum)
      {
         return Math.Max(minimum, Math.Min(maximum, value));
      }

      private static float Clamp(float value, float minimum, float maximum)
      {
         return Math.Max(minimum, Math.Min(maximum, value));
      }

      private sealed class AttemptResult
      {
         private AttemptResult(
            bool success,
            string translation,
            string error,
            Exception exception,
            bool retryable)
         {
            Success = success;
            Translation = translation;
            Error = error;
            Exception = exception;
            Retryable = retryable;
         }

         public bool Success { get; private set; }

         public string Translation { get; private set; }

         public string Error { get; private set; }

         public Exception Exception { get; private set; }

         public bool Retryable { get; private set; }

         public static AttemptResult Completed(string translation)
         {
            return new AttemptResult(true, translation, null, null, false);
         }

         public static AttemptResult Failed(
            string error,
            Exception exception,
            bool retryable)
         {
            return new AttemptResult(false, null, error, exception, retryable);
         }
      }

      private enum TranslationProvider
      {
         QwenMt,
         OpenAICompatible,
      }
   }
}
