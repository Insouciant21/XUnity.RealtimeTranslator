using System;
using System.Reflection;
using System.Reflection.Emit;

namespace XUnity.RealtimeTranslator
{
   internal static class RuntimeFieldSetter
   {
      public static void SetStaticInt(Type declaringType, string fieldName, int value)
      {
         FieldInfo field = FindStaticIntField(declaringType, fieldName);
         if ((int)field.GetValue(null) == value) return;

         DynamicMethod setter = new DynamicMethod(
            "Set" + fieldName,
            typeof(void),
            new[] { typeof(int) },
            declaringType,
            true);
         ILGenerator generator = setter.GetILGenerator();
         generator.Emit(OpCodes.Ldarg_0);
         generator.Emit(OpCodes.Stsfld, field);
         generator.Emit(OpCodes.Ret);
         ((Action<int>)setter.CreateDelegate(typeof(Action<int>)))(value);

         if ((int)field.GetValue(null) != value)
         {
            throw new InvalidOperationException(fieldName + " did not retain the configured value.");
         }
      }

      public static int GetStaticInt(Type declaringType, string fieldName)
      {
         return (int)FindStaticIntField(declaringType, fieldName).GetValue(null);
      }

      private static FieldInfo FindStaticIntField(Type declaringType, string fieldName)
      {
         if (declaringType == null) throw new ArgumentNullException("declaringType");
         FieldInfo field = declaringType.GetField(
            fieldName,
            BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
         if (field == null || field.FieldType != typeof(int))
         {
            throw new MissingFieldException(declaringType.FullName, fieldName);
         }
         return field;
      }
   }
}
