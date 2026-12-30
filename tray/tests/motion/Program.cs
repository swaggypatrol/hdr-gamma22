// Sample the actual WPF outlines without creating a window or changing desktop settings.
using System;
using System.Windows;
using HdrFlyout;

static double Tip(LiquidFrame frame) => frame.Pose.Near + frame.Pose.Depth;

foreach (string edge in new[] { "bottom", "top", "left", "right" })
{
    void Check(bool ok, string reason)
    {
        if (!ok) throw new InvalidOperationException($"{edge}: {reason}");
    }

    // Tray icon close to the far corner: the card can't be centered on it.
    var card = new Rect(0, 0, 320, 400);
    Point anchor = edge switch {
        "bottom" => new(312, 414), "top" => new(312, -14),
        "left" => new(-14, 392), _ => new(334, 392)
    };
    var motion = new LiquidMotion(card, anchor, edge, -440, 22);
    var rest = motion.Enter(LiquidMotion.EnterSeconds);
    Check(rest.Finished && rest.Outline.Bounds == card && rest.ContentOpacity == 1, "resting pose");
    Check(motion.Enter(0).Outline.IsEmpty(), "hidden at t=0");
    Check(Tip(motion.Enter(0.10)) >= Tip(rest) * 0.96, "slow opening");
    double rebound = Tip(motion.Enter(0.13)) - Tip(rest);
    Check(rebound > 0 && rebound < 12, "missing or excessive snap");

    var partial = motion.Enter(0.032);
    Check(motion.Exit(partial, 0) == partial, "jump on interrupted entry");
    Check(motion.Exit(partial, 0.14).Finished, "partial close took too long");
    double previous = Tip(rest), speed = 0;
    for (int i = 1; i <= 24; i++)
    {
        var frame = motion.Exit(rest, LiquidMotion.ExitSeconds * (i / 24d));
        double delta = previous - Tip(frame);
        Check(delta > speed, "not accelerating toward the tray");
        Check(frame.ContentOpacity is >= 0 and <= 1 && frame.SurfaceOpacity is >= 0 and <= 1, "opacity");
        Check(frame.Finished == (i == 24) && frame.Outline.IsEmpty() == frame.Finished, "exit boundary");
        previous = Tip(frame);
        speed = delta;
    }
    Console.WriteLine($"PASS {edge}: snap {rebound:F1} DIP, interrupt, gravity, bounds");
}
