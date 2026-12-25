// Stands in for LabVIEWCLI, g-cli, nipkg and nipbcli, so the actions can run without LabVIEW.
// Install-FakeCli.ps1 compiles it and copies it under each of those names.
//
// Every call is appended to FAKE_CLI_LOG as one JSON line: {"tool": "LabVIEWCLI", "args": [...]}.
//   FAKE_CLI_EXIT           exit code to return without doing anything else
//   FAKE_CLI_DELAY_SECONDS  time to wait first, to look like a hanging LabVIEW
//   FAKE_LUNIT_REPORT       JUnit file to deliver as the LUnit report. No report is written if unset.
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;

static class FakeCli
{
    static string Env(string name) { return Environment.GetEnvironmentVariable(name) ?? ""; }

    static string Json(string s)
    {
        var b = new StringBuilder("\"");
        foreach (var c in s)
        {
            if (c == '"' || c == '\\') b.Append('\\').Append(c);
            else if (c < ' ') b.AppendFormat("\\u{0:x4}", (int)c);
            else b.Append(c);
        }
        return b.Append('"').ToString();
    }

    static string Option(string[] args, string name)
    {
        var i = Array.FindIndex(args, a => a.Equals(name, StringComparison.OrdinalIgnoreCase));
        return i >= 0 && i + 1 < args.Length ? args[i + 1] : "";
    }

    static void WriteLUnitReport(string path)
    {
        if (Env("FAKE_LUNIT_REPORT") != "") File.Copy(Env("FAKE_LUNIT_REPORT"), path, true);
    }

    // lvci checks that a reported file exists.
    static void Build(string path)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        File.WriteAllText(path, "");
        Console.WriteLine(path);
    }

    static int Main(string[] args)
    {
        var tool = Path.GetFileNameWithoutExtension(Environment.GetCommandLineArgs()[0]);
        if (Env("FAKE_CLI_LOG") != "")
            File.AppendAllText(Env("FAKE_CLI_LOG"),
                "{\"tool\": " + Json(tool) + ", \"args\": [" + string.Join(", ", args.Select(Json)) + "]}\n");

        if (Env("FAKE_CLI_DELAY_SECONDS") != "") Thread.Sleep(1000 * int.Parse(Env("FAKE_CLI_DELAY_SECONDS")));
        if (Env("FAKE_CLI_EXIT") != "")
        {
            Console.WriteLine("Simulated failure");
            return int.Parse(Env("FAKE_CLI_EXIT"));
        }

        switch (tool.ToLowerInvariant())
        {
            case "labviewcli": return LabVIEWCLI(args);
            case "g-cli": return GCLI(args);
            case "nipkg": return Nipkg(args);
            case "nipbcli":
                Console.WriteLine("Output directory  C:\\fake build\\Package");
                Console.WriteLine("Filename          fake-package_1.2.3_windows_all.nipkg");
                return 0;
        }
        return 1;
    }

    static int LabVIEWCLI(string[] args)
    {
        Console.WriteLine("LabVIEWCLI started logging in file:  C:\\Temp\\lvtemporary_1.log");
        Console.WriteLine("Using LabVIEW: \"" + Option(args, "-LabVIEWPath") + "\"");
        Console.WriteLine("Operation output: ");
        switch (Option(args, "-OperationName"))
        {
            case "LUnit":
                WriteLUnitReport(Option(args, "-ReportPath"));
                break;
            case "ExecuteBuildSpec":
            case "ExecuteVersionedBuildSpec":
                Build("C:\\fake build\\" + Option(args, "-BuildSpecName") + ".nipkg");
                break;
            case "BuildVIP":
                Build("C:\\fake\\fake_package-" + Option(args, "-Version") + ".vip");
                break;
            case "RunVIAnalyzer":
                File.WriteAllText(Option(args, "-ReportPath"), string.Join("\r\n", new[] {
                    "VIs Analyzed\t2", "Total Tests Run\t10", "Passed Tests\t9", "Failed Tests\t1", "Skipped Tests\t0", "",
                    "Failed Tests (sorted by VI)", "Main.vi (C:\\fake\\Main.vi)", "Spell Check\tThe word \"teh\" is not in the dictionary", "",
                    "Testing Errors", "(none)" }));
                return 3; // some analyzer tests failed
        }
        Console.WriteLine("Operation succeeded.");
        return 0;
    }

    static int GCLI(string[] args)
    {
        if (args.Contains("lunit")) WriteLUnitReport(Option(args, "--report"));
        if (args.Contains("lvbuildspec")) Console.WriteLine("C:\\fake\\" + Option(args, "--buildspec") + ".nipkg");
        if (args.Contains("vipb")) Console.WriteLine("C:\\fake\\fake_package-" + Option(args, "--version") + ".vip");
        return 0;
    }

    static int Nipkg(string[] args)
    {
        if (args[0] == "feed-add-pkg")
            File.WriteAllText(Path.Combine(args[args.Length - 2], "Packages"),
                "Package: fake-package\nVersion: 1.2.3\nFilename: " + Path.GetFileName(args[args.Length - 1]) + "\n");
        if (args[0] == "list-fields") Console.WriteLine("UserVisible: yes\nStoreProduct: yes");
        if (args[0] == "list-installed") Console.WriteLine("fake-package\t1.2.3\twindows_all\tinstalled");
        return 0;
    }
}
