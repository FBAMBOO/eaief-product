# Isolated nine-view workspace

Run the following command at the repository root. U04 opens in the default browser for the synthetic `context-requester` principal. PowerShell lists the views available to each principal. Ctrl+C closes the service and cleans up its session file.

```powershell
.\ops\open_workspace.ps1 -IsolatedDevelopment
```

To use another registered principal concurrently, specify a Windows-protected local session file and open the required view from a second PowerShell window.

```powershell
.\ops\open_workspace.ps1 -IsolatedDevelopment -SessionFile "$env:TEMP\eaief-local.session"
.\ops\open_workspace.ps1 -SessionFile "$env:TEMP\eaief-local.session" -Actor resource-requester -View U05
```

U04 reopens the M05 package under the current identity and source permissions. It displays mandatory evidence, the actual input token count, source additions, removals and replacements, and outstanding measurements. U05 can independently reopen the same synthetic source, compare alternatives and read back the values. The service binds to loopback. The development entry point uses the W12-T08 component inventory, M04 persistent budgets, M13 consumer receipts and task dependency checks. `development-components.json` identifies inherited, revised and new wallet components.

The historical nine-view composition can be opened in a separate local process when its reviewed inputs are supplied. The two reviewed module copies retain their original digests in the controlled source environment.

```powershell
$svc = Join-Path $env:TEMP 'e3q11a/service/python.exe'
& $svc -I -B -X utf8 integrations/20261130/context-inspector/workspace.py serve --reviewed-components
```

The standalone W12-T08 resource workspace has its own launcher. Rebind its component inventory for the English candidate before relying on its results.

```powershell
& $svc -I -B -X utf8 integrations/20261130/context-inspector/archived_resource.py
```
