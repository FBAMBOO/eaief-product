# EAIEF 033 reference host for bounded choice requests

Install the component from a shell with an existing unpacked 033 reference distribution.

```powershell
python -I -B EAIEF-reference-host-choice-033.pyz --archive "C:\reference\EAIEF-REF.zip" --install-root "C:\reference\installed"
```

This command checks the SHA-256 of the 033 archive and every inventoried member of the installed distribution. It replaces only `tests/context/native_model.py`. An identical second install reports `already-installed`.

For an isolated worker that delivers authorized choice requests through `ContextService`, select the profile before starting the process.

```powershell
$env:EAIEF_NATIVE_HOST_PROFILE = 'choice-1024-2'
```

The existing `LocalModel.server()` entry point reads this setting. A caller can select the same profile for one hosted model instance with `model.server(profile="choice-1024-2")`. The setting accepts native token IDs and a positive output cap of one or two. The sum of input tokens and requested output must be at most 1024. The pinned service maps its physical context argument of 1025 to one 1280-token slot.

Keep the environment variable unset for workloads that use the original 033 output budget. To return the current PowerShell session to the default host, run `Remove-Item Env:EAIEF_NATIVE_HOST_PROFILE -ErrorAction SilentlyContinue`. An explicit `profile="legacy"` selects the default for an individual call.
