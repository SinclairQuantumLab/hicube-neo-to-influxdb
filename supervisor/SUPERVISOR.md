# Supervisor deployment

The supplied Windows and Linux files are templates for the same Supervisor
program:

```ini
[program:hicube-neo-to-influxdb]
```

- On Windows, follow the lab's archived
  [Supervisor setup guide](https://github.com/SinclairQuantumLab/supervisor-setting)
  using a separate Python 3.11 environment with `supervisor-win==4.7.0`. Copy
  `windows.conf.template` to
  `C:\supervisor\conf.d\hicube-neo-to-influxdb.conf` and ensure
  `C:\supervisor\logs` exists. Do not install Supervisor into this relay's
  `.venv`.
- On Linux, replace `USERNAME` in `linux.conf.template`, copy it into
  `/etc/supervisor/conf.d`, and ensure the configured `/var/log/supervisor`
  directory is writable by Supervisor.
- Prepare the project `.venv` before enabling the program. Startup wrappers run
  that interpreter directly and never invoke `uv` during a restart.
- Both templates intentionally ship with `autostart=false`. Install the private
  `imaq-secret` checkout and validate one separately authorized upload before
  changing the installed configuration to `autostart=true` and enabling it.

Both templates use `autorestart=unexpected`, bounded startup retries, and
rotating stdout/stderr logs.

## Authorized Windows activation sequence

Do not perform these external-state changes until they are separately
authorized. When authorization and credentials are available:

1. Confirm `settings.toml`, `imaq-secret/auth.toml`, and the prepared relay
   `.venv` exist without printing credential values.
2. Re-run tests, Ruff, the strict relay audit, and `--once --dry-run`.
3. Run exactly one authorized `--once` upload and query it back from InfluxDB,
   checking the documented measurement, tags, fields, types, and timestamp.
4. Install or repair the separate `supervisor-win` environment and the
   `C:\supervisor` configuration following the lab guide.
5. Copy the program template with `autostart=false`, then use that environment's
   `supervisorctl -c C:\supervisor\supervisord.conf reread` and `update`.
6. Start `hicube-neo-to-influxdb` explicitly, verify its state and logs, and
   stop it again before changing the installed program to `autostart=true`.
7. Only after the managed foreground check succeeds, enable the Supervisor
   Windows service at boot and verify one unexpected-exit restart.
