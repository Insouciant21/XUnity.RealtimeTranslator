using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace XUnity.RealtimeTranslator
{
   internal static class ConsoleEncoding
   {
      private const uint Utf8CodePage = 65001;

      public static bool ConfigureUtf8IfAvailable()
      {
         if (Environment.OSVersion.Platform != PlatformID.Win32NT)
         {
            return false;
         }

         try
         {
            if (GetConsoleOutputCP() == 0)
            {
               return false;
            }

            SetConsoleOutputCP(Utf8CodePage);
            SetConsoleCP(Utf8CodePage);

            UTF8Encoding utf8 = new UTF8Encoding(false);
            Console.OutputEncoding = utf8;
            try
            {
               Console.InputEncoding = utf8;
            }
            catch (IOException)
            {
               // Some Unity console hosts expose output but no readable input handle.
            }

            return GetConsoleOutputCP() == Utf8CodePage;
         }
         catch (IOException)
         {
            return false;
         }
         catch (SystemException)
         {
            return false;
         }
      }

      [DllImport("kernel32.dll")]
      private static extern uint GetConsoleOutputCP();

      [DllImport("kernel32.dll", SetLastError = true)]
      [return: MarshalAs(UnmanagedType.Bool)]
      private static extern bool SetConsoleOutputCP(uint codePageId);

      [DllImport("kernel32.dll", SetLastError = true)]
      [return: MarshalAs(UnmanagedType.Bool)]
      private static extern bool SetConsoleCP(uint codePageId);
   }
}
