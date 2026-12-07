using System.IO;
using System.Text;
using System.Text.Json;
using System.Windows;

namespace HdrFlyout;

internal sealed record MenuCommand(int Id, string Label, string Icon, string? Hint = null, bool SeparatorBefore = false);
internal sealed record MenuRequest(int[] Icon, int[] Work, int[] Monitor, int Dpi, int Boundary,
                                   string Edge, string State, string Status, string[] Lines, MenuCommand[] Commands);
internal sealed record MenuMessage(string Op, int RequestId, MenuRequest? Menu);
internal sealed record MenuReply(string Kind, int RequestId, int? Choice = null);

internal static class Program
{
    [STAThread]
    private static int Main()
    {
        try
        {
            using var input = new StreamReader(Console.OpenStandardInput(), Encoding.UTF8);
            using var output = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true };
#pragma warning disable WPF0001 // Opt into the WPF Fluent theme, including live system light/dark changes.
            var app = new Application { ThemeMode = ThemeMode.System, ShutdownMode = ShutdownMode.OnExplicitShutdown };
#pragma warning restore WPF0001
            JsonSerializerOptions.Web.GetTypeInfo(typeof(MenuMessage));
            JsonSerializerOptions.Web.GetTypeInfo(typeof(MenuReply));
            FlyoutWindow.WarmUp();
            bool ownerConnected = true;
            FlyoutWindow? active = null;
            int activeId = 0;
            void Reply(MenuReply reply)
            {
                if (!ownerConnected) return;
                try
                {
                    output.WriteLine(JsonSerializer.Serialize(reply, JsonSerializerOptions.Web));
                }
                catch (IOException error)
                {
                    ownerConnected = false;
                    WriteError(error);
                    app.Shutdown(1);
                }
            }
            app.Startup += async (_, _) =>
            {
                int status = 0;
                try
                {
                    // Keep reading while a window is open: a second click dismisses it, EOF exits.
                    while (ownerConnected && await Task.Run(input.ReadLine) is string line)
                    {
                        var message = JsonSerializer.Deserialize<MenuMessage>(line, JsonSerializerOptions.Web)
                            ?? throw new InvalidDataException("Empty tray menu request");
                        if (message.Op == "dismiss")
                        {
                            if (activeId == message.RequestId) active?.Dismiss(0);
                            continue;
                        }
                        if (message.Op != "open" || message.RequestId <= 0 || message.Menu is null || active is not null)
                            throw new InvalidDataException("Invalid or overlapping tray menu request");
                        var window = new FlyoutWindow(message.Menu);
                        active = window;
                        activeId = message.RequestId;
                        bool shown = false;
                        int? earlyChoice = null;
                        window.Closed += (_, _) =>
                        {
                            active = null;
                            if (shown) Reply(new MenuReply("choice", message.RequestId, window.Choice));
                            else earlyChoice = window.Choice;
                        };
                        window.OpenFromTray();
                        // Show/Activate can synchronously close a window whose focus was lost.
                        // Always acknowledge the open before returning even an immediate choice.
                        Reply(new MenuReply("shown", message.RequestId));
                        shown = true;
                        if (earlyChoice is int choice) Reply(new MenuReply("choice", message.RequestId, choice));
                    }
                }
                catch (Exception error)
                {
                    WriteError(error);
                    status = 1;
                }
                if (ownerConnected)
                {
                    ownerConnected = false;
                    app.Shutdown(status);
                }
            };
            return app.Run();
        }
        catch (Exception error)
        {
            WriteError(error);
            return 1;
        }
    }

    private static void WriteError(Exception error)
    {
        using var log = new StreamWriter(Console.OpenStandardError(), new UTF8Encoding(false));
        log.WriteLine(error);
    }
}
