using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using Newtonsoft.Json.Linq;
using FuzzySharp;

namespace XUnity.RealtimeTranslator
{
   internal sealed class TermEntry
   {
      public TermEntry(string source, string target)
      {
         Source = source;
         Target = target;
      }

      public string Source { get; }
      public string Target { get; }

   }

   internal sealed class TerminologyStore
   {
      private readonly object _reloadGate = new object();
      private readonly string _path;
      private readonly string _legacyTerminology;
      private TerminologySnapshot _snapshot = TerminologySnapshot.Empty;
      private DateTime _lastWriteUtc = DateTime.MinValue;
      private long _nextCheckUtcTicks = DateTime.MinValue.Ticks;

      public TerminologyStore(string path, string legacyTerminology)
      {
         _path = path;
         _legacyTerminology = legacyTerminology ?? string.Empty;
         Reload(true);
      }

      public IList<TermEntry> FindMatches(string text, int maximum)
      {
         Reload(false);
         List<TermEntry> matches = new List<TermEntry>();
         if (string.IsNullOrEmpty(text) || maximum <= 0) return matches;

         TerminologySnapshot snapshot = Volatile.Read(ref _snapshot);
         HashSet<string> matchedSources = new HashSet<string>(StringComparer.Ordinal);
         HashSet<string> exactSourcesInText = new HashSet<string>(StringComparer.Ordinal);
         List<TextRange> occupied = new List<TextRange>();
         for (int i = 0; i < snapshot.Terms.Length && matches.Count < maximum; i++)
         {
            TermEntry term = snapshot.Terms[i];
            int searchFrom = 0;
            int index = FindNextExactOccurrence(text, term.Source, searchFrom);
            bool added = false;
            while (index >= 0)
            {
               exactSourcesInText.Add(term.Source);
               if (!Overlaps(occupied, index, term.Source.Length))
               {
                  if (!added)
                  {
                     matches.Add(term);
                     matchedSources.Add(term.Source);
                     added = true;
                  }
                  occupied.Add(new TextRange(index, term.Source.Length));
               }
               searchFrom = index + 1;
               index = FindNextExactOccurrence(text, term.Source, searchFrom);
            }
         }

         if (matches.Count >= maximum) return matches;

         // Exact matches are preferred. Fuzzy matching only selects extra
         // glossary candidates; it never rewrites the source sent in the
         // glossary entry and does not need to identify a text position.
         List<FuzzyTermMatch> fuzzyMatches = new List<FuzzyTermMatch>();
         for (int i = 0; i < snapshot.FuzzyTerms.Length; i++)
         {
            TermEntry term = snapshot.FuzzyTerms[i];
            if (matchedSources.Contains(term.Source) || exactSourcesInText.Contains(term.Source)) continue;
            if (ConflictsWithExactMatch(term.Source, matches)) continue;

            int score = Fuzz.PartialRatio(term.Source, text);
            int threshold = GetFuzzyThreshold(term.Source.Length);
            if (score >= threshold)
            {
               fuzzyMatches.Add(new FuzzyTermMatch(term, score));
            }
         }

         fuzzyMatches.Sort(delegate(FuzzyTermMatch left, FuzzyTermMatch right)
         {
            int score = right.Score.CompareTo(left.Score);
            return score != 0 ? score : right.Term.Source.Length.CompareTo(left.Term.Source.Length);
         });

         for (int i = 0; i < fuzzyMatches.Count && matches.Count < maximum; i++)
         {
            matches.Add(fuzzyMatches[i].Term);
            matchedSources.Add(fuzzyMatches[i].Term.Source);
         }
         return matches;
      }

      private static bool Overlaps(List<TextRange> occupied, int start, int length)
      {
         int end = start + length;
         for (int i = 0; i < occupied.Count; i++)
         {
            if (start < occupied[i].End && end > occupied[i].Start) return true;
         }
         return false;
      }

      private static int FindNextExactOccurrence(string text, string source, int startIndex)
      {
         int index = text.IndexOf(source, startIndex, StringComparison.Ordinal);
         while (index >= 0)
         {
            if (HasValidKatakanaBoundaries(text, source, index)) return index;

            int next = index + 1;
            if (next >= text.Length) return -1;
            index = text.IndexOf(source, next, StringComparison.Ordinal);
         }
         return -1;
      }

      private static bool HasValidKatakanaBoundaries(string text, string source, int startIndex)
      {
         if (!IsAllKatakana(source)) return true;

         int endIndex = startIndex + source.Length;
         if (startIndex > 0 && IsKatakana(text[startIndex - 1])) return false;
         if (endIndex < text.Length && IsKatakana(text[endIndex])) return false;
         return true;
      }

      private static bool IsAllKatakana(string value)
      {
         if (value.Length == 0) return false;
         for (int i = 0; i < value.Length; i++)
         {
            if (!IsKatakana(value[i])) return false;
         }
         return true;
      }

      private static bool IsKatakana(char value)
      {
         return (value >= '\u30A0' && value <= '\u30FF')
            || (value >= '\u31F0' && value <= '\u31FF')
            || (value >= '\uFF66' && value <= '\uFF9F');
      }

      private static bool ConflictsWithExactMatch(string source, IList<TermEntry> matches)
      {
         for (int i = 0; i < matches.Count; i++)
         {
            if (matches[i].Source.IndexOf(source, StringComparison.Ordinal) >= 0
               || source.IndexOf(matches[i].Source, StringComparison.Ordinal) >= 0)
            {
               return true;
            }
         }
         return false;
      }

      private sealed class TextRange
      {
         public TextRange(int start, int length)
         {
            Start = start;
            End = start + length;
         }

         public int Start { get; private set; }
         public int End { get; private set; }
      }

      private static bool IsFuzzySource(string source)
      {
         if (source.Length < 5) return false;
         for (int i = 0; i < source.Length; i++)
         {
            char current = source[i];
            if (char.IsControl(current) || char.IsWhiteSpace(current)) return false;
            switch (current)
            {
               case '<':
               case '>':
               case '\\':
               case '%':
               case '{':
               case '}':
                  return false;
            }
         }
         return true;
      }

      private static int GetFuzzyThreshold(int length)
      {
         if (length <= 6) return 90;
         if (length <= 12) return 88;
         return 85;
      }

      private sealed class FuzzyTermMatch
      {
         public FuzzyTermMatch(TermEntry term, int score)
         {
            Term = term;
            Score = score;
         }

         public TermEntry Term { get; private set; }
         public int Score { get; private set; }
      }


      private void Reload(bool force)
      {
         long nowTicks = DateTime.UtcNow.Ticks;
         if (!force && nowTicks < Interlocked.Read(ref _nextCheckUtcTicks)) return;

         bool lockTaken = false;
         try
         {
            if (force)
            {
               Monitor.Enter(_reloadGate, ref lockTaken);
            }
            else
            {
               lockTaken = Monitor.TryEnter(_reloadGate);
               if (!lockTaken) return;
            }

            DateTime now = DateTime.UtcNow;
            if (!force && now.Ticks < Interlocked.Read(ref _nextCheckUtcTicks)) return;
            Interlocked.Exchange(ref _nextCheckUtcTicks, now.AddSeconds(2).Ticks);

            DateTime writeUtc = File.Exists(_path) ? File.GetLastWriteTimeUtc(_path) : DateTime.MinValue;
            if (!force && writeUtc == _lastWriteUtc) return;

            try
            {
               Dictionary<string, string> values = new Dictionary<string, string>(StringComparer.Ordinal);
               LoadFile(values);
               LoadLegacy(values);

               List<TermEntry> loaded = new List<TermEntry>();
               foreach (KeyValuePair<string, string> pair in values)
               {
                  loaded.Add(new TermEntry(pair.Key, pair.Value));
               }
               loaded.Sort(delegate(TermEntry left, TermEntry right)
               {
                  return right.Source.Length.CompareTo(left.Source.Length);
               });

               List<TermEntry> fuzzyTerms = new List<TermEntry>();
               for (int i = 0; i < loaded.Count; i++)
               {
                  if (IsFuzzySource(loaded[i].Source)) fuzzyTerms.Add(loaded[i]);
               }

               TerminologySnapshot snapshot = new TerminologySnapshot(
                  loaded.ToArray(),
                  fuzzyTerms.ToArray());
               Interlocked.Exchange(ref _snapshot, snapshot);
               _lastWriteUtc = writeUtc;
            }
            catch
            {
               // Keep the last valid glossary if the configurator is midway through a write.
            }
         }
         finally
         {
            if (lockTaken) Monitor.Exit(_reloadGate);
         }
      }

      private sealed class TerminologySnapshot
      {
         public static readonly TerminologySnapshot Empty = new TerminologySnapshot(
            new TermEntry[0],
            new TermEntry[0]);

         public TerminologySnapshot(TermEntry[] terms, TermEntry[] fuzzyTerms)
         {
            Terms = terms;
            FuzzyTerms = fuzzyTerms;
         }

         public TermEntry[] Terms { get; }
         public TermEntry[] FuzzyTerms { get; }
      }

      private void LoadFile(IDictionary<string, string> values)
      {
         if (!File.Exists(_path)) return;

         JToken root = JToken.Parse(File.ReadAllText(_path));
         JArray terms = root as JArray;
         if (terms == null && root.Type == JTokenType.Object)
         {
            terms = root["terms"] as JArray;
         }
         if (terms == null) return;

         for (int i = 0; i < terms.Count; i++)
         {
            JObject item = terms[i] as JObject;
            if (item == null) continue;
            if (item["enabled"] != null && item.Value<bool>("enabled") == false) continue;

            string source = ((string)item["source"] ?? string.Empty).Trim();
            string target = ((string)item["target"] ?? string.Empty).Trim();
            if (source.Length == 0 || target.Length == 0) continue;
            values[source] = target;
         }
      }

      private void LoadLegacy(IDictionary<string, string> values)
      {
         if (string.IsNullOrEmpty(_legacyTerminology)) return;

         string[] entries = _legacyTerminology.Split(new[] { '|' }, StringSplitOptions.RemoveEmptyEntries);
         for (int i = 0; i < entries.Length; i++)
         {
            int separator = entries[i].IndexOf("==", StringComparison.Ordinal);
            if (separator <= 0) continue;

            string source = entries[i].Substring(0, separator).Trim();
            string target = entries[i].Substring(separator + 2).Trim();
            if (source.Length == 0 || target.Length == 0) continue;
            values[source] = target;
         }
      }
   }
}
