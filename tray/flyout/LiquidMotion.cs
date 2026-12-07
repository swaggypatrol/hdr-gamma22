using System;
using System.Windows;
using System.Windows.Media;

namespace HdrFlyout;

internal readonly record struct LiquidPose(double Center, double Near, double Width, double Depth,
    double RadiusX, double RadiusY, double Tension);
internal sealed record LiquidFrame(Geometry Outline, double ContentOpacity,
    double ContentScaleX, double ContentScaleY,
    double ContentOffsetX, double ContentOffsetY, bool Finished, LiquidPose Pose);

internal sealed class LiquidMotion
{
    public const double EnterSeconds = 0.48, ExitSeconds = 0.40;
    private const double Power = 2.65;
    private const double CornerRadius = 14.0;
    private const double YStart = -2.2;
    private readonly Point anchor;
    private readonly Vector tangent, inward;
    private readonly double minX, maxX, originCenter;
    private readonly bool horizontal;
    private readonly LiquidPose rest;
    private static readonly LiquidPose Hidden = new(0, -36, 48, 34, 17 * 1.32, 17, 0);

    // Work in DIPs with y increasing into the work area and x along the taskbar.
    // The card may clamp near monitor corners while the liquid reservoir stays anchored at the icon
    // and strictly within the window's tangent bounds [minX, maxX].
    public LiquidMotion(Rect card, Point anchor, string edge, double minX, double maxX)
    {
        this.anchor = anchor;
        this.minX = minX;
        this.maxX = maxX;
        this.originCenter = maxX - minX >= Hidden.Width + 24
            ? Math.Clamp(0, minX + Hidden.Width / 2 + 12, maxX - Hidden.Width / 2 - 12)
            : (minX + maxX) / 2;
        (tangent, inward) = edge switch
        {
            "top" => (new Vector(1, 0), new Vector(0, 1)),
            "bottom" => (new Vector(1, 0), new Vector(0, -1)),
            "left" => (new Vector(0, 1), new Vector(1, 0)),
            "right" => (new Vector(0, 1), new Vector(-1, 0)),
            _ => throw new ArgumentOutOfRangeException(nameof(edge))
        };
        Vector offset = new Point(card.X + card.Width / 2, card.Y + card.Height / 2) - anchor;
        horizontal = tangent.X == 1;
        double restW = horizontal ? card.Width : card.Height;
        double restD = horizontal ? card.Height : card.Width;
        rest = new(offset * tangent, offset * inward - restD / 2,
            restW, restD,
            Math.Min(CornerRadius, restW / 2),
            Math.Min(CornerRadius, restD / 2), 0);
    }

    private static double Mix(double a, double b, double t) => a + (b - a) * t;

    private static double Smooth(double a, double b, double t)
    {
        double u = Math.Clamp((t - a) / (b - a), 0, 1);
        return u * u * (3 - 2 * u);
    }

    private static double Spring(double t, double damping, double frequency)
    {
        t = Math.Clamp(t, 0, 1);
        double decay = Math.Exp(-damping * frequency * t) *
            (Math.Cos(frequency * t) + damping * Math.Sin(frequency * t));
        return 1 - decay * (1 - Smooth(0.78, 1, t));
    }

    private (double scaleX, double scaleY, double offsetX, double offsetY) ContentTransform(LiquidPose pose)
    {
        double sT = Math.Max(0.05, pose.Width / Math.Max(rest.Width, 1));
        double sI = Math.Max(0.05, pose.Depth / Math.Max(rest.Depth, 1));
        double scaleX = horizontal ? sT : sI;
        double scaleY = horizontal ? sI : sT;
        double dx = pose.Center - rest.Center;
        double dy = (pose.Near + pose.Depth / 2) - (rest.Near + rest.Depth / 2);
        Vector shift = tangent * dx + inward * dy;
        return (scaleX, scaleY, shift.X, shift.Y);
    }

    public LiquidFrame Enter(double elapsedSeconds)
    {
        double t = Math.Clamp(elapsedSeconds / EnterSeconds, 0, 1);
        if (t >= 1) return new(BuildOutline(rest), 1, 1, 1, 0, 0, true, rest);

        double lift = Spring(t, 0.66, 6.6);
        double slide = Spring(Math.Pow(t, 1.25), 1.25, 6.4);
        double expandW = Spring(Math.Pow(t, 1.30), 1.20, 6.4);
        double expandD = Spring(Math.Pow(t, 1.18), 1.20, 6.4);
        double roundness = Smooth(0.18, 0.78, t);
        double tension = 66 * Smooth(0.01, 0.14, t) * (1 - Smooth(0.35, 0.64, t));

        LiquidPose pose = new(
            Mix(originCenter, rest.Center, slide),
            Mix(Hidden.Near, rest.Near, lift),
            Mix(Hidden.Width, rest.Width, expandW),
            Mix(Hidden.Depth, rest.Depth, expandD),
            Mix(Hidden.RadiusX, rest.RadiusX, roundness),
            Mix(Hidden.RadiusY, rest.RadiusY, roundness),
            tension);

        double opacity = Smooth(0.05, 0.28, t);
        var (scaleX, scaleY, offsetX, offsetY) = ContentTransform(pose);
        return new(BuildOutline(pose), opacity, scaleX, scaleY, offsetX, offsetY, false, pose);
    }

    public LiquidFrame Exit(LiquidFrame startFrame, double elapsedSeconds)
    {
        double t = Math.Clamp(elapsedSeconds / ExitSeconds, 0, 1);
        if (t <= 0) return startFrame with { Finished = false };
        if (t >= 1)
        {
            var (endSx, endSy, endOx, endOy) = ContentTransform(Hidden);
            return new(Geometry.Empty, 0, endSx, endSy, endOx, endOy, true, Hidden);
        }

        LiquidPose start = startFrame.Pose;
        // A cancelled, barely visible opening should not produce a second, larger droplet.
        double amount = Math.Clamp((start.Near - Hidden.Near) / Math.Max(rest.Near - Hidden.Near, 1), 0, 1);
        double pullX = Smooth(0.0, 0.92, Math.Pow(t, 0.88));
        double pullW = Smooth(0.0, 0.94, Math.Pow(t, 0.86));
        double pullD = Smooth(0.06, 0.96, Math.Pow(t, 0.95));
        double morphBack = Smooth(0.10, 0.75, t);
        double anticipate = amount * 3.0 * Math.Sin(Math.PI * Smooth(0.0, 0.32, t));
        double tension = 66 * Smooth(0.04, 0.26, t) * (1 - Smooth(0.74, 0.99, t));

        LiquidPose pose = new(
            Mix(start.Center, originCenter, pullX),
            Mix(start.Near, Hidden.Near, Math.Pow(t, 2.05)) + anticipate,
            Mix(start.Width, Hidden.Width, pullW),
            Mix(start.Depth, Hidden.Depth, pullD),
            Mix(start.RadiusX, Hidden.RadiusX, morphBack),
            Mix(start.RadiusY, Hidden.RadiusY, morphBack),
            start.Tension * (1 - Smooth(0.0, 0.24, t)) + amount * tension);

        double opacity = startFrame.ContentOpacity * (1 - Smooth(0.65, 0.92, t));
        var (scaleX, scaleY, offsetX, offsetY) = ContentTransform(pose);
        return new(BuildOutline(pose), opacity, scaleX, scaleY, offsetX, offsetY, false, pose);
    }

    // Signed distance approximation to a box with G2 curvature-continuous superelliptical corners.
    private static double Distance(double x, double y, double halfW, double halfH, double rx, double ry)
    {
        double dx = Math.Abs(x) - halfW, dy = Math.Abs(y) - halfH;
        if (dx <= -rx || dy <= -ry) return Math.Max(dx, dy);
        double u = 1 + dx / rx, v = 1 + dy / ry;
        double lp = Math.Pow(Math.Pow(u, Power) + Math.Pow(v, Power), 1 / Power);
        return (lp - 1) * Math.Sqrt((u * u + v * v) / (u * u / (rx * rx) + v * v / (ry * ry)));
    }

    private Geometry BuildOutline(LiquidPose p)
    {
        double halfW = Math.Max(1, p.Width / 2);
        double halfH = Math.Max(1, p.Depth / 2);
        double cy = p.Near + halfH;
        double rx = Math.Clamp(p.RadiusX, 0.5, halfW);
        double ry = Math.Clamp(p.RadiusY, 0.5, halfH);
        double k = p.Tension;

        if (k <= 0.001 && p.Near + p.Depth <= 0.05) return Geometry.Empty;

        // Compact icon-focused reservoir clamped strictly inside the window's visible tangent bounds.
        double resBaseHalfW = Math.Clamp(p.Width * 0.24, 24, 46);
        double boundL = minX + 12, boundR = maxX - 12;
        double resLeft, resRight;
        if (boundR - boundL <= 24)
        {
            resLeft = minX + 4;
            resRight = Math.Max(resLeft + 2, maxX - 4);
        }
        else
        {
            resLeft = Math.Max(boundL, originCenter - resBaseHalfW);
            resRight = Math.Min(boundR, originCenter + resBaseHalfW);
            if (resRight - resLeft < 24)
            {
                if (resRight >= boundR) resLeft = Math.Max(boundL, resRight - 24);
                else resRight = Math.Min(boundR, resLeft + 24);
            }
        }
        double resCenter = (resLeft + resRight) / 2;
        double resHalfW = (resRight - resLeft) / 2;
        double resRx = Math.Min(26 * 1.32, resHalfW);

        double Field(double x, double y)
        {
            double card = Distance(x - p.Center, y - cy, halfW, halfH, rx, ry);
            if (k <= 0.001) return card;
            double reservoir = Distance(x - resCenter, y + 28, resHalfW, 26, resRx, 26);
            double h = Math.Max(0, 1 - Math.Abs(card - reservoir) / k);
            return Math.Min(card, reservoir) - h * h * h * k / 6;
        }

        // Because both SDFs are convex & symmetric and Smin is monotone, the row minimum always
        // lies in [min(resCenter, p.Center), max(resCenter, p.Center)], avoiding diagonal neck tears.
        (double x, double value) MinField(double y)
        {
            if (k <= 0.001 || y >= k - 2)
                return (p.Center, Distance(0, y - cy, halfW, halfH, rx, ry));

            double xA = Math.Min(resCenter, p.Center);
            double xB = Math.Max(resCenter, p.Center);
            if (xB - xA < 0.5)
            {
                double mid = 0.5 * (xA + xB);
                return (mid, Field(mid, y));
            }

            const int samples = 8;
            double step = (xB - xA) / samples;
            double bestX = xA, bestF = Field(xA, y);
            for (int i = 1; i <= samples; i++)
            {
                double x = xA + i * step;
                double f = Field(x, y);
                if (f < bestF) { bestF = f; bestX = x; }
            }

            double clampedCard = Math.Clamp(resCenter, p.Center - halfW + rx, p.Center + halfW - rx);
            double fCard = Field(clampedCard, y);
            if (fCard < bestF) { bestF = fCard; bestX = clampedCard; }

            double lo = Math.Max(xA, bestX - step), hi = Math.Min(xB, bestX + step);
            for (int i = 0; i < 4; i++)
            {
                double m1 = lo + (hi - lo) / 3, m2 = hi - (hi - lo) / 3;
                double f1 = Field(m1, y), f2 = Field(m2, y);
                if (f1 < f2)
                {
                    if (f1 < bestF) { bestF = f1; bestX = m1; }
                    hi = m2;
                }
                else
                {
                    if (f2 < bestF) { bestF = f2; bestX = m2; }
                    lo = m1;
                }
            }
            return (bestX, bestF);
        }

        double leftLimit = Math.Min(resLeft, p.Center - halfW) - k - 2;
        double rightLimit = Math.Max(resRight, p.Center + halfW) + k + 2;
        Point ToScreen(double x, double y) => anchor + tangent * x + inward * y;

        double BoundaryX(double y, double inside, double outside)
        {
            for (int i = 0; i < 16; i++)
            {
                double mid = (inside + outside) / 2;
                if (Field(mid, y) <= 0) inside = mid;
                else outside = mid;
            }
            return inside;
        }

        var outline = new StreamGeometry();
        using (var path = outline.Open())
        {
            void AddSpan(double from, double to)
            {
                if (to <= 0.05 || to - from <= 0.25) return;
                bool touchesTop = from <= YStart + 1e-4;
                int steps = Math.Clamp((int)Math.Ceiling((to - from) * 1.6), 40, 144);
                var leftPts = new Point[steps + 1];
                var rightPts = new Point[steps + 1];

                for (int i = 0; i <= steps; i++)
                {
                    double y = Mix(from, to, (1 - Math.Cos(i * Math.PI / steps)) / 2);
                    double left, right;
                    if (k <= 0.001 || y >= k - 2)
                    {
                        double v = Math.Clamp((Math.Abs(y - cy) - halfH + ry) / ry, 0, 1);
                        double extent = halfW - rx + rx * Math.Pow(Math.Max(0, 1 - Math.Pow(v, Power)), 1 / Power);
                        left = p.Center - extent;
                        right = p.Center + extent;
                    }
                    else
                    {
                        double ySample = y;
                        if (i == 0 && !touchesTop) ySample = Math.Min(from + 1e-3, (from + to) * 0.5);
                        else if (i == steps) ySample = Math.Max(to - 1e-3, (from + to) * 0.5);

                        var (seedX, minF) = MinField(ySample);
                        if (minF <= 0)
                        {
                            left = BoundaryX(ySample, seedX, leftLimit);
                            right = BoundaryX(ySample, seedX, rightLimit);
                        }
                        else
                        {
                            left = right = seedX;
                        }
                    }
                    leftPts[i] = ToScreen(left, y);
                    rightPts[i] = ToScreen(right, y);
                }

                path.BeginFigure(leftPts[0], true, true);
                if (touchesTop)
                    path.LineTo(rightPts[0], false, false);
                else if ((rightPts[0] - leftPts[0]).Length >= 1e-3)
                    path.LineTo(rightPts[0], true, true);

                for (int i = 1; i <= steps; i++)
                    path.LineTo(rightPts[i], true, true);

                int leftStart = (leftPts[steps] - rightPts[steps]).Length >= 1e-3 ? steps : steps - 1;
                for (int i = leftStart; i >= 1; i--)
                    path.LineTo(leftPts[i], true, true);
            }

            if (k <= 0.001)
            {
                AddSpan(Math.Max(p.Near, YStart), p.Near + p.Depth);
            }
            else
            {
                double end = Math.Max(0, p.Near + p.Depth) + k / 6 + 0.2;
                double ySplit = end > k - 1.0 ? Math.Max(YStart + 1.0, k - 1.0) : end;
                bool inside = MinField(YStart).value <= 0;
                double from = YStart, previous = YStart;

                for (double y = Math.Min(YStart + 0.5, ySplit); ; y = Math.Min(y + 0.5, ySplit))
                {
                    bool next = MinField(y).value <= 0;
                    if (next != inside)
                    {
                        double a = next ? y : previous, b = next ? previous : y;
                        for (int i = 0; i < 12; i++)
                        {
                            double mid = (a + b) / 2;
                            if (MinField(mid).value <= 0) a = mid;
                            else b = mid;
                        }
                        if (next) from = a;
                        else AddSpan(from, a);
                        inside = next;
                    }
                    if (y >= ySplit) break;
                    previous = y;
                }

                if (inside)
                    AddSpan(from, Math.Max(ySplit, p.Near + p.Depth));
                else if (p.Near + p.Depth > ySplit)
                    AddSpan(Math.Max(p.Near, ySplit), p.Near + p.Depth);
            }
        }

        outline.Freeze();
        return outline;
    }
}
