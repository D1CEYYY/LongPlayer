using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("LongPlayer")]
[assembly: AssemblyProduct("LongPlayer")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Launcher
{
    static string FindPython()
    {
        foreach (RegistryKey root in new[] { Registry.CurrentUser, Registry.LocalMachine })
            using (RegistryKey k = root.OpenSubKey(@"Software\Python\PythonCore\3.12\InstallPath"))
            {
                string dir = k == null ? null : k.GetValue("") as string;
                if (dir != null && File.Exists(Path.Combine(dir, "pythonw.exe"))) return Path.Combine(dir, "pythonw.exe");
            }
        string usual = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python\Python312\pythonw.exe");
        return File.Exists(usual) ? usual : null;
    }

    [STAThread]
    static void Main(string[] args)
    {
        string script = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "player.py");
        string python = FindPython();
        if (python == null || !File.Exists(script))
        {
            MessageBox.Show(python == null ? "Не найден Python 3.12, он нужен для LongPlayer." : "Рядом с программой нет файла player.py.", "LongPlayer");
            return;
        }
        string line = "\"" + script + "\"";
        if (args.Length > 0) line += " \"" + args[0] + "\"";
        Process.Start(new ProcessStartInfo(python, line) { UseShellExecute = false });
    }
}
