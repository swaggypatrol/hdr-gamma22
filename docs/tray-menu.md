# Tray menu

The same Windows 11 Fluent menu opens with either mouse button on **γ**. The current desktop and app status appears above six commands. Use the arrow keys and Enter to choose a command. Escape, clicking outside, or clicking the icon again dismisses the menu.

## Window placement

The tray asks the shell for the icon rectangle. It positions the flyout relative to the taskbar edge on that monitor, accounting for the work area, DPI, and negative virtual desktop coordinates. System colors determine the light or dark appearance. Long command labels, hints and status lines wrap. Status content can scroll on a small display.

## Motion

The opening animation lasts 280 ms. It reaches nearly full size at about 100 ms, overshoots slightly and settles. On dismissal the shape narrows and accelerates toward the icon over 180 ms. An interrupted opening returns from its current position with a shorter duration. If Windows animations are disabled, the menu appears and disappears directly.

## Process and failure handling

The Python tray preloads the WPF process in [tray/flyout](../tray/flyout). A private standard input/output channel carries structured commands, status lines and request IDs. Each opening must receive a matching `shown` reply within 1.5 seconds. Once visible, the menu can wait indefinitely for the user. A missing acknowledgement or dismissal timeout causes the tray to discard the unresponsive menu child and create a new one on the next click. Normal tray exit closes the menu process.

The release includes a self-contained executable. There is no separate menu login task. The menu neither changes desktop state nor modifies apps directly.

## Verification

Tests cover the six command IDs, status-dependent labels, cancellation, missing replies, request matching, four taskbar edges, multiple displays and negative coordinates. The motion test samples WPF geometry without opening a window. For a manual check, test keyboard navigation, click outside, click the icon twice and reopen with Windows animations disabled. Check actual command results separately from the display animation.
