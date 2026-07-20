using System;
using System.Net;

namespace XUnity.RealtimeTranslator
{
   internal static class HttpConnectionLimiter
   {
      public static void Configure(Uri requestUri, int maxConcurrency)
      {
         if (requestUri == null) throw new ArgumentNullException(nameof(requestUri));
         if (maxConcurrency <= 0) throw new ArgumentOutOfRangeException(nameof(maxConcurrency));

         // Mono may discard an idle ServicePoint and recreate it with the process default.
         // Keep that default high enough, then refresh the current per-host limit as well.
         if (ServicePointManager.DefaultConnectionLimit < maxConcurrency)
         {
            ServicePointManager.DefaultConnectionLimit = maxConcurrency;
         }

         ServicePoint servicePoint = ServicePointManager.FindServicePoint(requestUri);
         servicePoint.ConnectionLimit = maxConcurrency;
      }
   }
}
