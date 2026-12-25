using System.Reflection;

[assembly: AssemblyFileVersion(Unified.ReleaseVersion.Current + ".0")]
[assembly: AssemblyInformationalVersion(Unified.ReleaseVersion.Current)]

namespace Unified {
 internal static class ReleaseVersion {
  internal const string Current = "2.5.0";
 }
}
