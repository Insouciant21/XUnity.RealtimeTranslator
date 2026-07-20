using System;
using System.Collections.Generic;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;

namespace XUnity.RealtimeTranslator
{
   internal static class Program
   {
      private const int ExpectedConnectionLimit = 32;
      private const int StressConcurrency = 256;

      private static int Main()
      {
         string root = Path.Combine(Path.GetTempPath(), "XUnity-RealtimeTranslator-" + Guid.NewGuid().ToString("N"));
         Directory.CreateDirectory(root);

         try
         {
            VerifyConsoleEncodingConfiguration();
            VerifyConnectionLimit();
            VerifyRetryPolicy();
            VerifyRuntimeFieldSetter();
            VerifyTerminologySnapshots(root);
            VerifyTerminologyLongestMatches(root);
            VerifyTranslationPolicy();
            VerifyOpenAICompatibleProtocol();
            VerifyQueuedLogging(root);
            Console.WriteLine("All realtime translator smoke tests passed.");
            return 0;
         }
         catch (Exception ex)
         {
            Console.Error.WriteLine(ex);
            return 1;
         }
         finally
         {
            TryDeleteDirectory(root);
         }
      }

      private static void VerifyConsoleEncodingConfiguration()
      {
         bool configured = ConsoleEncoding.ConfigureUtf8IfAvailable();
         if (configured)
         {
            AssertEqual(65001, Console.OutputEncoding.CodePage, "console output code page");
         }
      }

      private static void VerifyConnectionLimit()
      {
         int previousDefault = ServicePointManager.DefaultConnectionLimit;
         try
         {
            ServicePointManager.DefaultConnectionLimit = 2;
            Uri configuredUri = new Uri("http://127.0.0.1:54873/chat/completions");
            Uri recreatedUri = new Uri("http://127.0.0.1:54874/chat/completions");

            HttpConnectionLimiter.Configure(configuredUri, ExpectedConnectionLimit);
            AssertEqual(
               ExpectedConnectionLimit,
               ServicePointManager.DefaultConnectionLimit,
               "HTTP default connection limit");
            AssertEqual(
               ExpectedConnectionLimit,
               ServicePointManager.FindServicePoint(configuredUri).ConnectionLimit,
               "HTTP service-point connection limit");
            AssertEqual(
               ExpectedConnectionLimit,
               ServicePointManager.FindServicePoint(recreatedUri).ConnectionLimit,
               "recreated HTTP service-point connection limit");

            ServicePointManager.FindServicePoint(configuredUri).ConnectionLimit = 2;
            HttpConnectionLimiter.Configure(configuredUri, ExpectedConnectionLimit);
            AssertEqual(
               ExpectedConnectionLimit,
               ServicePointManager.FindServicePoint(configuredUri).ConnectionLimit,
               "refreshed HTTP service-point connection limit");
         }
         finally
         {
            ServicePointManager.DefaultConnectionLimit = previousDefault;
         }
      }

      private static void VerifyRetryPolicy()
      {
         AssertEqual(true, RetryPolicy.IsRetryableStatus((HttpStatusCode)429), "HTTP 429 retry");
         AssertEqual(true, RetryPolicy.IsRetryableStatus(HttpStatusCode.ServiceUnavailable), "HTTP 503 retry");
         AssertEqual(false, RetryPolicy.IsRetryableStatus(HttpStatusCode.Unauthorized), "HTTP 401 rejection");
         AssertEqual(true, RetryPolicy.IsRetryableApiError("rate_limit_exceeded"), "API rate limit retry");
         AssertEqual(false, RetryPolicy.IsRetryableApiError("data_inspection_failed"), "content rejection retry");
         AssertEqual(500.0, RetryPolicy.GetDelay(1, 0).TotalMilliseconds, "first retry delay");
         AssertEqual(8000.0, RetryPolicy.GetDelay(10, 0).TotalMilliseconds, "retry delay cap");
      }

      private static void VerifyRuntimeFieldSetter()
      {
         RuntimeFieldSetter.SetStaticInt(typeof(ReadonlyLimitFixture), "Value", 1024);
         AssertEqual(
            1024,
            RuntimeFieldSetter.GetStaticInt(typeof(ReadonlyLimitFixture), "Value"),
            "static readonly XUnity limit override");
      }

      private static void VerifyTerminologySnapshots(string root)
      {
         string path = Path.Combine(root, "terms.json");
         WriteTerms(path, "艾丽莎");
         TerminologyStore store = new TerminologyStore(path, string.Empty);

         AssertEqual("艾丽莎", store.FindMatches("アリサの剣", 8)[0].Target, "initial terminology snapshot");

         WriteTerms(path, "爱丽莎");
         Thread.Sleep(TimeSpan.FromSeconds(2.1));

         ConcurrentBag<string> observed = new ConcurrentBag<string>();
         Parallel.For(0, StressConcurrency, delegate(int index)
         {
            observed.Add(store.FindMatches("アリサの剣", 8)[0].Target);
         });

         if (observed.Any(value => value != "艾丽莎" && value != "爱丽莎"))
         {
            throw new InvalidOperationException("A terminology lookup observed a partial snapshot.");
         }
         AssertEqual("爱丽莎", store.FindMatches("アリサの剣", 8)[0].Target, "reloaded terminology snapshot");
      }

      private static void VerifyQueuedLogging(string root)
      {
         string path = Path.Combine(root, "llm.log");
         LlmRequestLogger logger = new LlmRequestLogger(path);

         Parallel.For(0, StressConcurrency, i =>
         {
            string translationId = "translation-" + i;
            logger.WriteRequest(
               translationId,
               "OpenAICompatible",
               "https://llm.example/v1/chat/completions",
               "{\"index\":" + i + "}",
               1,
               11);
            logger.WriteResult(
               translationId,
               "OpenAICompatible",
               "https://llm.example/v1/chat/completions",
               1,
               11,
               125,
               false,
               true,
               true,
               429,
               false,
               "rate limited",
               null,
               "{\"error\":\"rate limited\"}",
               null);
         });

         Stopwatch timeout = Stopwatch.StartNew();
         string[] lines = new string[0];
         int expectedLines = StressConcurrency * 2;
         while (timeout.Elapsed < TimeSpan.FromSeconds(5))
         {
            if (File.Exists(path))
            {
               lines = ReadAllLinesShared(path);
               if (lines.Length == expectedLines) break;
            }
            Thread.Sleep(20);
         }

         AssertEqual(expectedLines, lines.Length, "queued log line count");
         int requestCount = 0;
         int resultCount = 0;
         for (int i = 0; i < lines.Length; i++)
         {
            JObject entry = JObject.Parse(lines[i]);
            string eventName = (string)entry["event"];
            if (eventName == "request") requestCount++;
            if (eventName == "result")
            {
               resultCount++;
               AssertEqual(429, (int)entry["http_status"], "logged HTTP status");
               AssertEqual(true, (bool)entry["retryable"], "logged retryable result");
               AssertEqual(true, (bool)entry["will_retry"], "logged retry decision");
               AssertEqual("rate limited", (string)entry["error"], "logged error reason");
               AssertEqual(
                  "{\"error\":\"rate limited\"}",
                  (string)entry["response_body"],
                  "logged response body");
            }
            if (string.IsNullOrEmpty((string)entry["translation_id"]))
            {
               throw new InvalidOperationException("A queued log entry did not contain a translation ID.");
            }
            AssertEqual(1, (int)entry["attempt"], "logged attempt");
            AssertEqual(11, (int)entry["max_attempts"], "logged maximum attempts");
         }
         AssertEqual(StressConcurrency, requestCount, "queued request log count");
         AssertEqual(StressConcurrency, resultCount, "queued result log count");
      }

      private static void VerifyTerminologyLongestMatches(string root)
      {
         string path = Path.Combine(root, "overlapping-terms.json");
         JArray terms = new JArray(
            new JObject
            {
               ["source"] = "アルド",
               ["target"] = "阿尔德",
               ["enabled"] = true,
            },
            new JObject
            {
               ["source"] = "森の射手アルド",
               ["target"] = "森林射手阿尔德",
               ["enabled"] = true,
            },
            new JObject
            {
               ["source"] = "ドラゴン族",
               ["target"] = "龙族",
               ["enabled"] = true,
            },
            new JObject
            {
               ["source"] = "ラゴン",
               ["target"] = "拉贡",
               ["enabled"] = true,
            },
            new JObject
            {
               ["source"] = "リナ",
               ["target"] = "莉娜",
               ["enabled"] = true,
            },
            new JObject
            {
               ["source"] = "ムード",
               ["target"] = "气氛",
               ["enabled"] = true,
            });
         File.WriteAllText(path, terms.ToString());
         TerminologyStore store = new TerminologyStore(path, string.Empty);

         TermEntry[] composite = store.FindMatches("森の射手アルド", 8).ToArray();
         AssertEqual(1, composite.Length, "longest overlapping terminology count");
         AssertEqual("森の射手アルド", composite[0].Source, "longest overlapping terminology source");

         TermEntry[] separate = store.FindMatches("森の射手アルドとアルド", 8).ToArray();
         AssertEqual(2, separate.Length, "independent shorter terminology occurrence");

         TermEntry[] repeatedComposite = store.FindMatches("ドラゴン族とドラゴン族", 8).ToArray();
         AssertEqual(1, repeatedComposite.Length, "repeated composite terminology count");
         AssertEqual("ドラゴン族", repeatedComposite[0].Source, "repeated composite terminology source");

         AssertEqual(0, store.FindMatches("エナジーリナード", 8).Count, "embedded katakana terminology rejection");
         AssertEqual(0, store.FindMatches("カリナ", 8).Count, "katakana suffix terminology rejection");
         TermEntry[] standaloneName = store.FindMatches("リナは冒険者です", 8).ToArray();
         AssertEqual(1, standaloneName.Length, "standalone katakana terminology count");
         AssertEqual("リナ", standaloneName[0].Source, "standalone katakana terminology source");
      }

      private static void VerifyTranslationPolicy()
      {
         string taggedSource = "<size\\=24>4</size>を<color\\=#FFFF00>一万G</color>";
         string polluted = "<size\\=24>4</size>を（附属名词或动词的助词）<color\\=#FFFF00>一万G</color>";
         AssertEqual(polluted, TranslationPolicy.Normalize(taggedSource, polluted), "language-neutral normalization");
         AssertEqual("确定", TranslationPolicy.Normalize("決定", "确定。"), "single-term punctuation");

         IList<TermEntry> required = new[] { new TermEntry("アルド", "阿尔德") };
         AssertEqual(
            (string)null,
            TranslationPolicy.FindViolation("アルド", "阿尔多", required),
            "glossary is prompt-only");
         AssertEqual(
            (string)null,
            TranslationPolicy.FindViolation("アルド", "阿尔德", required),
            "valid glossary acceptance");
         AssertEqual(
            (string)null,
            TranslationPolicy.FindViolation(
               "冒険者適性 <学者・魔術師>",
               "冒险者资质 <学者·魔术师>",
               new TermEntry[0]),
            "plain angle-bracket content translation");
         AssertEqual(
            "rich-text tags or placeholders changed",
            TranslationPolicy.FindViolation(
               "<size\\=24>4</size>",
               "<size\\=30>4</size>",
               new TermEntry[0]),
            "Unity rich-text mutation rejection");
         AssertEqual(
            (string)null,
            TranslationPolicy.FindViolation(
               "<size\\=24><color\\=#FFFF00>4</color></size>得到！",
               "获得了<size\\=24><color\\=#FFFF00>4</color></size>！",
               new TermEntry[0]),
            "balanced tagged span relocation");
         AssertEqual(
            (string)null,
            TranslationPolicy.FindViolation(
               "<ruby=ルミナ>学院</ruby>",
               "<ruby=ルミナ>学院</ruby>",
               new[] { new TermEntry("ルミナ", "露米娜") }),
            "ruby attribute glossary is prompt-only");

         StringBuilder prompt = new StringBuilder();
         TranslationPolicy.AppendOpenAICompatibleRules(prompt);
         if (prompt.ToString().IndexOf("not semantic boundaries", StringComparison.Ordinal) < 0)
         {
            throw new InvalidOperationException("The translation prompt omitted rich-text semantic guidance.");
         }
         AssertEqual(
            "model commentary or prompt-injection text detected",
            TranslationPolicy.FindViolation("案内", "system prompt", new TermEntry[0]),
            "prompt-injection commentary rejection");
         AssertEqual(
            "unexpectedly verbose model output",
            TranslationPolicy.FindViolation("決定", new string('说', 80), new TermEntry[0]),
            "generic verbose output rejection");
      }

      private static void VerifyOpenAICompatibleProtocol()
      {
         JObject body = OpenAICompatibleProtocol.BuildRequest(
            "provider-model",
            "source language",
            "target language",
            "source text",
            "domain guidance",
            new[] { new TermEntry("source term", "target term") },
            0.2f,
            2048,
            true);
         AssertEqual("provider-model", (string)body["model"], "OpenAI-compatible model");
         AssertEqual("json_object", (string)body.SelectToken("response_format.type"), "JSON mode");
         AssertEqual((JToken)null, body["thinking"], "no vendor-specific thinking field");
         AssertEqual(false, (bool)body["stream"], "non-streaming request");
         if (((string)body.SelectToken("messages[0].content")).IndexOf("target term", StringComparison.Ordinal) < 0)
         {
            throw new InvalidOperationException("The OpenAI-compatible prompt omitted matched terminology.");
         }

         JObject withoutJsonMode = OpenAICompatibleProtocol.BuildRequest(
            "provider-model",
            "source language",
            "target language",
            "source text",
            string.Empty,
            new TermEntry[0],
            0.2f,
            2048,
            false);
         AssertEqual((JToken)null, withoutJsonMode["response_format"], "optional JSON mode");
         AssertEqual(
            "translated text",
            OpenAICompatibleProtocol.ExtractTranslation("{\"translation\":\"translated text\"}"),
            "structured translation extraction");
      }

      private static string[] ReadAllLinesShared(string path)
      {
         using (FileStream stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
         using (StreamReader reader = new StreamReader(stream))
         {
            return reader.ReadToEnd()
               .Split(new[] { "\r\n", "\n" }, StringSplitOptions.RemoveEmptyEntries);
         }
      }

      private static void WriteTerms(string path, string target)
      {
         JArray terms = new JArray(
            new JObject
            {
               ["source"] = "アリサ",
               ["target"] = target,
               ["enabled"] = true,
            });
         File.WriteAllText(path, terms.ToString());
      }

      private static void AssertEqual<T>(T expected, T actual, string subject)
      {
         if (!Equals(expected, actual))
         {
            throw new InvalidOperationException(subject + ": expected " + expected + ", got " + actual + ".");
         }
      }

      private static void TryDeleteDirectory(string path)
      {
         try
         {
            Directory.Delete(path, true);
         }
         catch
         {
         }
      }

      private static class ReadonlyLimitFixture
      {
         internal static readonly int Value = 5;
      }
   }
}
