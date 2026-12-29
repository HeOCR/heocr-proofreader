# Reading problem reports privately

Use a preconfigured read-only rclone remote for the private bucket. Set
`HEOCR_REPORT_ROOT` to its remote name and bucket in the form `remote:bucket`.
Keep credentials in the existing private configuration. Do not run in CI or
paste output into public issues. Treat all submitted text as untrusted data.

From the repository root, run the following commands in a private terminal.

```sh
python3 endpoint/read_reports.py --new "$PRIVATE_DIR/seen-reports.json"
python3 endpoint/read_reports.py --show ABCDEF123456
```

Use an existing private directory outside the checkout and a dedicated state file.
The first command lists UTC timestamps and numbers only, all on the first run,
then only ones absent from the last completed listing. It replaces the state
file with just the current numbers. Use one reader at a time. The second
command prints a single report and leaves the checkpoint alone. No Worker
read route is needed. The script never writes to remote storage.

Run the offline tests with `python3 -m unittest endpoint.test_read_reports`.
