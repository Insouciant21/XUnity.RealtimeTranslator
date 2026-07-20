using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;
using Newtonsoft.Json;

namespace XUnity.RealtimeTranslator
{
   internal sealed class LlmRequestLogger
   {
      private readonly string _path;
      private readonly ConcurrentQueue<string> _pending = new ConcurrentQueue<string>();
      private int _drainScheduled;

      public LlmRequestLogger(string path)
      {
         _path = path;
      }

      public void Write(string provider, string url, string body, int attempt = 1, int maxAttempts = 1)
      {
         WriteRequest(string.Empty, provider, url, body, attempt, maxAttempts);
      }

      public void WriteRequest(
         string translationId,
         string provider,
         string url,
         string body,
         int attempt,
         int maxAttempts)
      {
         Enqueue(CreateRequestJsonLine(translationId, provider, url, body, attempt, maxAttempts));
      }

      public void WriteResult(
         string translationId,
         string provider,
         string url,
         int attempt,
         int maxAttempts,
         long elapsedMilliseconds,
         bool success,
         bool retryable,
         bool willRetry,
         int? httpStatus,
         bool timedOut,
         string error,
         string exception,
         string responseBody,
         string translation)
      {
         Enqueue(CreateResultJsonLine(
            translationId,
            provider,
            url,
            attempt,
            maxAttempts,
            elapsedMilliseconds,
            success,
            retryable,
            willRetry,
            httpStatus,
            timedOut,
            error,
            exception,
            responseBody,
            translation));
      }

      private void Enqueue(string line)
      {
         if (string.IsNullOrEmpty(_path)) return;

         try
         {
            _pending.Enqueue(line);
            ScheduleDrain();
         }
         catch
         {
            // Diagnostics must never block or fail a translation request.
         }
      }

      private void ScheduleDrain()
      {
         if (Interlocked.CompareExchange(ref _drainScheduled, 1, 0) != 0) return;

         try
         {
            if (!ThreadPool.QueueUserWorkItem(delegate { Drain(); }))
            {
               Interlocked.Exchange(ref _drainScheduled, 0);
            }
         }
         catch
         {
            Interlocked.Exchange(ref _drainScheduled, 0);
         }
      }

      private void Drain()
      {
         try
         {
            List<string> batch = new List<string>();
            string line;
            while (_pending.TryDequeue(out line)) batch.Add(line);
            if (batch.Count == 0) return;

            string directory = Path.GetDirectoryName(_path);
            if (!string.IsNullOrEmpty(directory)) Directory.CreateDirectory(directory);

            using (FileStream stream = new FileStream(
               _path,
               FileMode.Append,
               FileAccess.Write,
               FileShare.ReadWrite))
            using (StreamWriter writer = new StreamWriter(stream, new UTF8Encoding(false)))
            {
               for (int i = 0; i < batch.Count; i++) writer.WriteLine(batch[i]);
            }
         }
         catch
         {
            // Diagnostics must never block or fail a translation request.
         }
         finally
         {
            Interlocked.Exchange(ref _drainScheduled, 0);
            if (!_pending.IsEmpty) ScheduleDrain();
         }
      }

      private static string CreateRequestJsonLine(
         string translationId,
         string provider,
         string url,
         string body,
         int attempt,
         int maxAttempts)
      {
         StringBuilder line = new StringBuilder();
         AppendCommonFields(line, "request", translationId, provider, url, attempt, maxAttempts);
         line.Append(",\"body\":");
         line.Append(JsonConvert.ToString(body ?? string.Empty));
         line.Append('}');
         return line.ToString();
      }

      private static string CreateResultJsonLine(
         string translationId,
         string provider,
         string url,
         int attempt,
         int maxAttempts,
         long elapsedMilliseconds,
         bool success,
         bool retryable,
         bool willRetry,
         int? httpStatus,
         bool timedOut,
         string error,
         string exception,
         string responseBody,
         string translation)
      {
         StringBuilder line = new StringBuilder();
         AppendCommonFields(line, "result", translationId, provider, url, attempt, maxAttempts);
         line.Append(",\"elapsed_ms\":");
         line.Append(Math.Max(0L, elapsedMilliseconds));
         line.Append(",\"success\":");
         line.Append(success ? "true" : "false");
         line.Append(",\"retryable\":");
         line.Append(retryable ? "true" : "false");
         line.Append(",\"will_retry\":");
         line.Append(willRetry ? "true" : "false");
         line.Append(",\"http_status\":");
         line.Append(httpStatus.HasValue ? httpStatus.Value.ToString() : "null");
         line.Append(",\"timed_out\":");
         line.Append(timedOut ? "true" : "false");
         line.Append(",\"error\":");
         line.Append(JsonConvert.ToString(error));
         line.Append(",\"exception\":");
         line.Append(JsonConvert.ToString(exception));
         line.Append(",\"response_body\":");
         line.Append(JsonConvert.ToString(responseBody));
         line.Append(",\"translation\":");
         line.Append(JsonConvert.ToString(translation));
         line.Append('}');
         return line.ToString();
      }

      private static void AppendCommonFields(
         StringBuilder line,
         string eventName,
         string translationId,
         string provider,
         string url,
         int attempt,
         int maxAttempts)
      {
         line.Append("{\"timestamp\":");
         line.Append(JsonConvert.ToString(DateTime.Now.ToString("o")));
         line.Append(",\"event\":");
         line.Append(JsonConvert.ToString(eventName));
         line.Append(",\"translation_id\":");
         line.Append(JsonConvert.ToString(translationId ?? string.Empty));
         line.Append(",\"provider\":");
         line.Append(JsonConvert.ToString(provider ?? string.Empty));
         line.Append(",\"url\":");
         line.Append(JsonConvert.ToString(url ?? string.Empty));
         line.Append(",\"attempt\":");
         line.Append(Math.Max(1, attempt));
         line.Append(",\"max_attempts\":");
         line.Append(Math.Max(1, maxAttempts));
      }
   }
}
