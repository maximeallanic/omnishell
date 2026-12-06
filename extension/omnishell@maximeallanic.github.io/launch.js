import Gio from 'gi://Gio';

// Launch contexts for what the user just did in the Shell (a click or key press on a search result or a task link).
// The xdg-activation token a launched app carries decides whether Mutter raises its window or only shows
// "<app> is ready"; it is only honoured when minted with the time of the user's input.

// global.get_current_time() is the time of the event being handled, and CurrentTime (0) outside an event handler:
// then the server's current time is the closest thing to the user's last input.
function userTime() {
    return global.get_current_time() || global.display.get_current_time_roundtrip();
}

export function userLaunchContext() {
    return global.create_app_launch_context(userTime(), -1);
}

// Startup id (XDG_ACTIVATION_TOKEN value) of a launch of `appInfo` tied to the user's input, or null.
export function activationToken(appInfo) {
    return appInfo ? userLaunchContext().get_startup_notify_id(appInfo, []) : null;
}

// GNOME Settings on its Online Accounts page, launched with the token of the click that asked for it.
export function openOnlineAccounts() {
    const info = Gio.AppInfo.create_from_commandline('gnome-control-center online-accounts', null,
        Gio.AppInfoCreateFlags.SUPPORTS_STARTUP_NOTIFICATION);
    try {
        info.launch([], userLaunchContext());
    } catch (e) {
        console.error(`omnishell: cannot open Online Accounts (${e.message})`);
    }
}
