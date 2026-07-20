using System;
using System.Net;

namespace XUnity.RealtimeTranslator
{
   internal static class RetryPolicy
   {
      public const int DefaultMaxRetries = 10;
      public const int MaximumMaxRetries = 30;
      public const int DefaultMaxConsecutiveErrors = 1024;
      public const int MinimumMaxConsecutiveErrors = 5;
      public const int MaximumMaxConsecutiveErrors = 100000;

      public static bool IsRetryableStatus(HttpStatusCode status)
      {
         int code = (int)status;
         return status == HttpStatusCode.RequestTimeout
            || code == 429
            || code >= 500;
      }

      public static bool IsRetryableApiError(string code)
      {
         string value = (code ?? string.Empty).Trim().ToLowerInvariant();
         return value.Contains("rate_limit")
            || value.Contains("server_error")
            || value.Contains("temporarily_unavailable")
            || value.Contains("timeout")
            || value.Contains("overloaded");
      }

      public static TimeSpan GetDelay(int retryNumber, int jitterSeed)
      {
         int exponent = Math.Max(0, Math.Min(4, retryNumber - 1));
         double seconds = Math.Min(8.0, 0.5 * Math.Pow(2.0, exponent));
         uint mixed = unchecked((uint)jitterSeed * 2654435761U);
         return TimeSpan.FromMilliseconds((seconds * 1000.0) + (mixed % 251U));
      }
   }
}
