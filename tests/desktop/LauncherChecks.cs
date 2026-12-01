using System;
using SafeFlow.Desktop;

internal static class LauncherChecks
{
    public static int Main()
    {
        Uri address;
        if (!BankAddress.TryRead("http://127.0.0.1:8790/", out address) || address.Port != 8790)
            throw new Exception("The launcher must accept the bank's local address.");

        foreach (string value in new[] {
            "https://example.org/", "http://127.0.0.1:8790/another-app",
            "http://user@127.0.0.1:8790/", "http://127.0.0.1:8790/?key=example",
            "http://127.0.0.1:8790/#another-app", "an invalid address"
        })
            if (BankAddress.TryRead(value, out address))
                throw new Exception("The launcher accepted an address outside its local bank endpoint.");
        return 0;
    }
}
