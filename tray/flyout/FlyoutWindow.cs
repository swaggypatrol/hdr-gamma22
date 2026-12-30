using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Shapes;

namespace HdrFlyout;

internal sealed class FlyoutWindow : Window
{
    [DllImport("user32.dll", SetLastError = true)]
    private static extern bool SetWindowPos(IntPtr hwnd, IntPtr after, int x, int y,
                                            int width, int height, uint flags);

    private readonly List<MenuItem> items = new();
    private readonly Canvas overlay = new();
    private readonly ScrollViewer panel;
    private readonly Path outline = new() { IsHitTestVisible = false };
    private readonly ScaleTransform contentScale = new(1, 1);
    private readonly TranslateTransform contentOffset = new(0, 0);
    private readonly BitmapCache animationCache;
    private readonly Stopwatch clock = new();
    private readonly LiquidMotion motion;
    private readonly Rect card;
    private readonly Int32Rect pixels;
    private LiquidFrame frame;
    private LiquidFrame? closeFrom;
    private bool closing;
    private bool rendering;

    internal int Choice { get; private set; }

    internal void OpenFromTray()
    {
        Show();
        // The tray grants this resident process the foreground for this click.
        // A topmost window can be visible while the hidden tray HWND still owns the keyboard.
        if (!closing && IsVisible) Activate();
    }

    internal static void WarmUp()
    {
        // Layout one representative Fluent item and initialize the layered HWND without ever showing it.
        // Actual menus always use the current icon position, monitor, status and command list from the tray.
        int[] bounds = [0, 0, 800, 600];
        var sample = new MenuRequest([380, 600, 420, 640], bounds, bounds, 96, 600, "bottom",
            "on", "开", ["桌面"], [new MenuCommand(1, "应用", "\uECAA")]);
        var window = new FlyoutWindow(sample);
        new WindowInteropHelper(window).EnsureHandle();
        window.Close();
    }

    internal FlyoutWindow(MenuRequest request)
    {
        Title = "HDR Gamma 2.2";
        WindowStyle = WindowStyle.None;
        AllowsTransparency = true;
        Background = Brushes.Transparent;
        ResizeMode = ResizeMode.NoResize;
        ShowInTaskbar = false;
        Topmost = true;
        WindowStartupLocation = WindowStartupLocation.Manual;
        UseLayoutRounding = true;
        FontFamily = new FontFamily("Segoe UI Variable Text, Microsoft YaHei UI");
        FontSize = 14;
        SetResourceReference(ForegroundProperty, "ContextMenuForeground");

        var surface = new Canvas { ClipToBounds = true };
        Content = surface;
        surface.Children.Add(outline);
        surface.Children.Add(overlay);
        outline.SetResourceReference(Shape.FillProperty, "ContextMenuBackground");
        outline.SetResourceReference(Shape.StrokeProperty, "ContextMenuBorderBrush");
        outline.StrokeThickness = 1;
        if (!SystemParameters.HighContrast)
            outline.Effect = new DropShadowEffect
            {
                BlurRadius = 22,
                ShadowDepth = 5,
                Direction = 270,
                Color = Colors.Black,
                Opacity = 0.28
            };

        // Keep menu measurements in DIP, and move the HWND in physical pixels. A secondary
        // monitor's origin cannot be converted to WPF's virtual desktop using the primary DPI.
        double scale = request.Dpi / 96d;
        var w = request.Work;
        var edge = request.Edge;
        double left = w[0] / scale, top = w[1] / scale;
        double right = w[2] / scale, bottom = w[3] / scale;
        double boundary = request.Boundary / scale;
        if (edge == "bottom") bottom = Math.Min(bottom, boundary);
        if (edge == "top") top = Math.Max(top, boundary);
        if (edge == "right") right = Math.Min(right, boundary);
        if (edge == "left") left = Math.Max(left, boundary);

        const double gap = 14;
        double maxHeight = Math.Max(1, bottom - top - 2 * gap);
        double width = Math.Min(320, Math.Max(1, right - left - 2 * gap));
        panel = BuildPanel(request, maxHeight);
        RenderOptions.SetBitmapScalingMode(panel, BitmapScalingMode.HighQuality);
        animationCache = new BitmapCache(scale) { SnapsToDevicePixels = false };
        panel.Width = width;
        panel.MaxHeight = maxHeight;
        overlay.Children.Add(panel);
        panel.Measure(new Size(width, maxHeight));
        double height = Math.Ceiling(panel.DesiredSize.Height);

        var icon = request.Icon;
        bool verticalEdge = edge is "left" or "right";
        var anchor = verticalEdge
            ? new Point(boundary, (icon[1] + icon[3]) / (2 * scale))
            : new Point((icon[0] + icon[2]) / (2 * scale), boundary);
        double x = edge switch {
            "left" => left + gap, "right" => right - width - gap,
            _ => Math.Clamp(anchor.X - width / 2, left + gap, Math.Max(left + gap, right - width - gap))
        };
        double y = edge switch {
            "top" => top + gap, "bottom" => bottom - height - gap,
            _ => Math.Clamp(anchor.Y - height / 2, top + gap, Math.Max(top + gap, bottom - height - gap))
        };
        var envelope = new Rect(x, y, width, height);
        // Reserve room for the compact icon-focused taskbar reservoir (up to 48 DIPs per side).
        envelope.Union(verticalEdge ? new Rect(anchor.X, anchor.Y - 48, 0, 96)
                                    : new Rect(anchor.X - 48, anchor.Y, 96, 0));
        // Room for drop shadow (BlurRadius=22 + ShadowDepth=5) and spring overshoot without clipping.
        envelope.Inflate(38, 38);
        var monitor = request.Monitor;
        int px = Math.Max(monitor[0], (int)Math.Floor(envelope.Left * scale));
        int py = Math.Max(monitor[1], (int)Math.Floor(envelope.Top * scale));
        int pr = Math.Min(monitor[2], (int)Math.Ceiling(envelope.Right * scale));
        int pb = Math.Min(monitor[3], (int)Math.Ceiling(envelope.Bottom * scale));
        // The bridge may touch the taskbar, but the transparent window never covers the icon.
        if (edge == "bottom") pb = Math.Min(pb, request.Boundary);
        if (edge == "right") pr = Math.Min(pr, request.Boundary);
        if (edge == "top") py = Math.Max(py, request.Boundary);
        if (edge == "left") px = Math.Max(px, request.Boundary);
        pixels = new Int32Rect(px, py, pr - px, pb - py);
        card = new Rect(x - px / scale, y - py / scale, width, height);
        anchor.Offset(-px / scale, -py / scale);
        Width = pixels.Width / scale;
        Height = pixels.Height / scale;
        outline.Width = overlay.Width = Width;
        outline.Height = overlay.Height = Height;
        Canvas.SetLeft(panel, card.Left);
        Canvas.SetTop(panel, card.Top);
        panel.Height = height;
        panel.RenderTransformOrigin = new Point(0.5, 0.5);
        panel.RenderTransform = new TransformGroup { Children = { contentScale, contentOffset } };
        double minX = verticalEdge ? -anchor.Y : -anchor.X;
        double maxX = verticalEdge ? Height - anchor.Y : Width - anchor.X;
        motion = new LiquidMotion(card, anchor, edge, minX, maxX);
        frame = motion.Enter(0);
        Apply(frame);

        SourceInitialized += (_, _) => Place();
        Loaded += (_, _) => {
            Place();
            if (closing) return;
            if (Animate) StartFrames();
            else Apply(motion.Enter(LiquidMotion.EnterSeconds));
        };
        Deactivated += (_, _) => Dismiss(0);
        MouseButtonEventHandler dismissOutside = (_, e) => {
            if (!card.Contains(e.GetPosition(surface))) Dismiss(0);
        };
        PreviewMouseDown += dismissOutside;
        AddHandler(Mouse.PreviewMouseDownOutsideCapturedElementEvent, dismissOutside, true);
        PreviewKeyDown += Navigate;
        Closed += (_, _) => StopFrames();
    }

    private void Place()
    {
        const uint noActivate = 0x10, noZOrder = 0x4;
        if (!SetWindowPos(new WindowInteropHelper(this).Handle, IntPtr.Zero,
            pixels.X, pixels.Y, pixels.Width, pixels.Height, noActivate | noZOrder))
            throw new Win32Exception();
    }

    private ScrollViewer BuildPanel(MenuRequest request, double maxHeight)
    {
        var body = new StackPanel { Margin = new Thickness(1, 1, 1, 4) };
        var heading = new DockPanel { Margin = new Thickness(15, 11, 15, 5) };
        var state = new TextBlock { Text = request.Status, VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(8, 0, 0, 0), FontSize = 12 };
        state.SetResourceReference(TextBlock.ForegroundProperty, request.State == "error"
            ? "SystemFillColorCriticalBrush" : "TextFillColorSecondaryBrush");
        DockPanel.SetDock(state, Dock.Right);
        heading.Children.Add(state);
        heading.Children.Add(new TextBlock { Text = Title, FontSize = 17, FontWeight = FontWeights.SemiBold });
        body.Children.Add(heading);

        var statuses = new StackPanel { Margin = new Thickness(15, 0, 15, 3) };
        foreach (var statusLine in request.Lines)
        {
            var line = new TextBlock { Text = statusLine, FontSize = 12,
                Margin = new Thickness(0, 1, 0, 1), TextWrapping = TextWrapping.Wrap };
            line.SetResourceReference(TextBlock.ForegroundProperty, "TextFillColorSecondaryBrush");
            statuses.Children.Add(line);
        }
        body.Children.Add(new ScrollViewer { Content = statuses,
            MaxHeight = Math.Min(156, maxHeight * 0.3), Focusable = false,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled });

        var menu = new Menu {
            IsMainMenu = false, Background = Brushes.Transparent,
            HorizontalContentAlignment = HorizontalAlignment.Stretch,
            ItemsPanel = new ItemsPanelTemplate(new FrameworkElementFactory(typeof(StackPanel)))
        };
        AutomationProperties.SetName(menu, Title);
        Grid.SetIsSharedSizeScope(menu, true);
        body.Children.Add(menu);
        foreach (var command in request.Commands)
        {
            if (command.SeparatorBefore)
            {
                var separator = new Separator { IsHitTestVisible = false };
                separator.SetResourceReference(StyleProperty, MenuItem.SeparatorStyleKey);
                menu.Items.Add(separator);
            }
            var labels = new StackPanel();
            bool hint = !string.IsNullOrEmpty(command.Hint);
            labels.Children.Add(new TextBlock { Text = command.Label,
                TextWrapping = TextWrapping.Wrap });
            if (hint)
            {
                var detail = new TextBlock { Text = command.Hint,
                    FontSize = 12, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) };
                detail.SetResourceReference(TextBlock.ForegroundProperty, "TextFillColorSecondaryBrush");
                labels.Children.Add(detail);
            }
            var symbol = new TextBlock {
                FontFamily = new FontFamily("Segoe Fluent Icons, Segoe MDL2 Assets"), FontSize = 16,
                Width = 20, TextAlignment = TextAlignment.Center,
                Text = command.Icon
            };
            var item = new MenuItem { Header = labels, Icon = symbol, Tag = command.Id };
            // Preserve the actual menu-item template, hover, focus visuals and UIA Invoke provider.
            item.SetResourceReference(TemplateProperty, MenuItem.SubmenuItemTemplateKey);
            AutomationProperties.SetName(item, hint ? $"{command.Label}（{command.Hint}）" : command.Label);
            item.Click += (_, _) => Dismiss(command.Id);
            // This Menu lives in our animated window. WPF only handles right-click
            // selection itself when the MenuItem's parent is an actual ContextMenu.
            item.PreviewMouseRightButtonUp += (_, e) => {
                if (!new Rect(item.RenderSize).Contains(e.GetPosition(item))) return;
                e.Handled = true;
                Dismiss(command.Id);
            };
            items.Add(item);
            menu.Items.Add(item);
        }
        return new ScrollViewer { Content = body, Focusable = false,
            VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
    }

    private void Navigate(object sender, KeyEventArgs e)
    {
        if (e.Key == Key.Escape)
        {
            e.Handled = true;
            Dismiss(0);
            return;
        }
        if (closing || items.Count == 0) return;
        int selected = items.FindIndex(item => item.IsKeyboardFocusWithin);
        int next;
        switch (e.Key)
        {
            case Key.Home: next = 0; break;
            case Key.End: next = items.Count - 1; break;
            case Key.Up: next = selected <= 0 ? items.Count - 1 : selected - 1; break;
            case Key.Down: next = (selected + 1) % items.Count; break;
            case Key.Enter:
                e.Handled = true;
                if (selected >= 0) Dismiss((int)items[selected].Tag);
                return;
            default: return;
        }
        e.Handled = true;
        items[next].Focus();
        items[next].BringIntoView();
    }

    private static bool Animate => SystemParameters.ClientAreaAnimation && SystemParameters.MenuAnimation;

    private void Apply(LiquidFrame next)
    {
        frame = next;
        outline.Data = next.Outline;
        outline.Opacity = next.SurfaceOpacity;
        overlay.Clip = next.Outline;
        overlay.Opacity = next.ContentOpacity;
        contentScale.ScaleX = next.ContentScaleX;
        contentScale.ScaleY = next.ContentScaleY;
        contentOffset.X = next.ContentOffsetX;
        contentOffset.Y = next.ContentOffsetY;
        overlay.IsHitTestVisible = !closing && next.ContentOpacity > 0.5;
    }

    internal void Dismiss(int choice)
    {
        if (closing) return;
        closing = true;
        Choice = choice;
        if (!Animate || !IsLoaded || frame.Outline.IsEmpty()) { Close(); return; }
        closeFrom = frame;
        overlay.IsHitTestVisible = false;
        StartFrames();
    }

    private void StartFrames()
    {
        panel.CacheMode = animationCache;
        clock.Restart();
        if (rendering) return;
        rendering = true;
        CompositionTarget.Rendering += RenderFrame;
    }

    private void StopFrames()
    {
        if (rendering) CompositionTarget.Rendering -= RenderFrame;
        rendering = false;
        clock.Stop();
        if (!closing) panel.CacheMode = null;
    }

    private void RenderFrame(object? sender, EventArgs e)
    {
        double seconds = clock.Elapsed.TotalSeconds;
        Apply(closeFrom is null ? motion.Enter(seconds) : motion.Exit(closeFrom, seconds));
        if (!frame.Finished) return;
        StopFrames();
        if (closing) Close();
    }
}
