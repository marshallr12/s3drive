use std::process::Command;

fn cli() -> Command {
    Command::new(env!("CARGO_BIN_EXE_s3drive"))
}

#[test]
fn mount_requires_explicit_config_and_mountpoint() {
    let result = cli().arg("mount").output().unwrap();
    assert!(!result.status.success());
    let error = String::from_utf8_lossy(&result.stderr);
    assert!(error.contains("<CONFIG> <MOUNTPOINT>"), "{error}");
}

#[cfg(any(target_os = "linux", windows))]
#[test]
fn cache_mount_overlap_is_rejected_before_creating_state() {
    let temporary = tempfile::tempdir().unwrap();
    let mount = temporary.path().join("mount");
    std::fs::create_dir(&mount).unwrap();
    let local = mount.join("cache");
    let path = local
        .to_str()
        .unwrap()
        .replace('\\', "\\\\")
        .replace('"', "\\\"");
    let config = temporary.path().join("drive.toml");
    std::fs::write(
        &config,
        format!(
            "{}\n[cache]\ndirectory=\"{path}\"\n",
            include_str!("../../../examples/s3drive.toml")
        ),
    )
    .unwrap();
    let result = cli()
        .arg("mount")
        .arg(&config)
        .arg(&mount)
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("separate local trees"));
    assert!(
        !local.exists(),
        "overlap validation created cache data inside the mount"
    );
}

#[cfg(any(target_os = "linux", windows))]
#[test]
fn writable_state_mount_overlap_is_rejected_before_evidence_or_state_access() {
    let temporary = tempfile::tempdir().unwrap();
    let mount = temporary.path().join("mount");
    std::fs::create_dir(&mount).unwrap();
    let local = mount.join("state");
    let missing = temporary.path().join("missing-evidence.toml");
    let example = include_str!("../../../examples/s3drive.toml")
        .replace("version = 1", "version = 2")
        .replace("read-only", "read-write");
    let config = temporary.path().join("drive.toml");
    std::fs::write(&config,format!("{example}\n[writes]\ndirectory={:?}\n[[writes.sources]]\nalias='documents'\npolicy={:?}\nplan={:?}\nreport={:?}\n",local.to_str().unwrap(),missing.to_str().unwrap(),missing.to_str().unwrap(),missing.to_str().unwrap())).unwrap();
    let result = cli().arg("mount").arg(config).arg(mount).output().unwrap();
    assert!(!result.status.success());
    assert!(
        String::from_utf8_lossy(&result.stderr).contains("separate local trees"),
        "{}",
        String::from_utf8_lossy(&result.stderr)
    );
    assert!(
        !local.exists(),
        "overlap validation created writable state inside mount"
    );
}

#[test]
fn config_and_state_commands_work_without_credentials() {
    let config =
        std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../examples/s3drive.toml");
    assert!(
        cli()
            .arg("config-check")
            .arg(config)
            .status()
            .unwrap()
            .success()
    );
    let dir = tempfile::tempdir().unwrap();
    let state = dir.path().join("state");
    for _ in 0..2 {
        assert!(
            cli()
                .arg("init-state")
                .arg("--directory")
                .arg(&state)
                .status()
                .unwrap()
                .success()
        );
    }
    assert!(state.join("metadata.sqlite3").is_file());
}

#[tokio::test]
async fn explicit_source_endpoint_region_and_profile_override_ambient_settings() {
    use std::time::Duration;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let endpoint = format!("http://{}", listener.local_addr().unwrap());
    let server = tokio::spawn(async move {
        tokio::time::timeout(Duration::from_secs(10), async {
            let (mut socket, _) = listener.accept().await.unwrap();
            let mut headers = Vec::new();
            while !headers.ends_with(b"\r\n\r\n") {
                assert!(headers.len() < 16384);
                headers.push(socket.read_u8().await.unwrap());
            }
            socket.write_all(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\nETag: \"fixture\"\r\nConnection: close\r\n\r\n").await.unwrap();
            String::from_utf8(headers).unwrap()
        }).await.unwrap()
    });
    let dir = tempfile::tempdir().unwrap();
    let config = dir.path().join("drive.toml");
    let profiles = dir.path().join("credentials");
    let aws_config = dir.path().join("aws-config");
    std::fs::write(&config, format!("version = 1\nmode = 'read-only'\n[[sources]]\nalias = 'docs'\nbucket = 'test-bucket'\nregion = 'us-east-1'\nendpoint = '{endpoint}'\nprofile = 'fixture'\npath_style = true\nallow_http_loopback = true\n")).unwrap();
    std::fs::write(
        &profiles,
        "[fixture]\naws_access_key_id = TESTPROFILE\naws_secret_access_key = TESTPROFILESECRET\n",
    )
    .unwrap();
    std::fs::write(&aws_config, "").unwrap();
    let mut command = tokio::process::Command::new(env!("CARGO_BIN_EXE_s3drive"));
    command
        .arg("stat")
        .arg(config)
        .arg("docs/file")
        .env("AWS_SHARED_CREDENTIALS_FILE", profiles)
        .env("AWS_CONFIG_FILE", aws_config)
        .env("AWS_ACCESS_KEY_ID", "TESTENV")
        .env("AWS_SECRET_ACCESS_KEY", "TESTENVSECRET")
        .env_remove("AWS_SESSION_TOKEN")
        .env("AWS_PROFILE", "nonexistent")
        .env("AWS_ENDPOINT_URL", "http://127.0.0.1:1")
        .env("AWS_ENDPOINT_URL_S3", "http://127.0.0.1:1")
        .env("AWS_REGION", "wrong-region")
        .env("AWS_DEFAULT_REGION", "wrong-region")
        .env("AWS_EC2_METADATA_DISABLED", "true")
        .kill_on_drop(true);
    let result = tokio::time::timeout(Duration::from_secs(10), command.output()).await;
    if result.is_err() {
        server.abort();
        let _ = server.await;
        panic!("CLI network command timed out");
    }
    let result = result.unwrap().unwrap();
    if !result.status.success() {
        server.abort();
        let _ = server.await;
        panic!("CLI failed: {}", String::from_utf8_lossy(&result.stderr));
    }
    let headers = server.await.unwrap();
    assert!(headers.starts_with("HEAD /test-bucket/file "));
    assert!(headers.contains("Credential=TESTPROFILE/"));
    assert!(headers.contains("/us-east-1/s3/aws4_request"));
    assert!(!headers.contains("TESTENV"));
    assert!(String::from_utf8_lossy(&result.stdout).contains("size: 3"));
}

#[test]
fn authority_refuses_remote_bind_before_reading_token_or_creating_state() {
    let root = tempfile::tempdir().unwrap();
    let state = root.path().join("authority");
    let result = cli()
        .arg("authority-serve")
        .arg("--directory")
        .arg(&state)
        .arg("--token-file")
        .arg(root.path().join("missing-secret"))
        .args(["--listen", "0.0.0.0:43128"])
        .output()
        .unwrap();
    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("loopback"));
    assert!(!state.exists());
}

#[test]
fn authority_tls_requires_complete_private_material_before_creating_state() {
    let root = tempfile::tempdir().unwrap();
    let key =
        s3drive_state::create_private_secret(&root.path().join("key"), b"never-print-private-key")
            .unwrap();
    for pair in [false, true] {
        let state = root.path().join(if pair { "invalid" } else { "missing" });
        let mut command = cli();
        command
            .arg("authority-serve")
            .arg("--directory")
            .arg(&state)
            .arg("--token-file")
            .arg(root.path().join("absent.token"))
            .arg("--tls-key")
            .arg(&key);
        if pair {
            command.arg("--tls-cert").arg(&key);
        }
        let result = command.output().unwrap();
        assert!(!result.status.success());
        assert!(!state.exists());
        assert!(result.stdout.is_empty());
        assert!(!String::from_utf8_lossy(&result.stderr).contains("never-print-private-key"));
    }
}

#[test]
fn managed_token_mount_overlap_is_rejected_before_secret_access() {
    let root = tempfile::tempdir().unwrap();
    let mount = root.path().join("mount");
    std::fs::create_dir(&mount).unwrap();
    let config = root.path().join("managed.toml");
    let token = mount.join("authority.token");
    std::fs::write(&config,format!("version=3\nmode='read-only'\n[managed]\nauthority='http://127.0.0.1:43128/v1/namespace'\nvolume='00000000000000000000000000000001'\ntoken_file={:?}\n[[managed.stores]]\nid='00000000000000000000000000000002'\nsource='docs'\n[[sources]]\nalias='docs'\nbucket='test-bucket'\nregion='us-east-1'\n",token.to_str().unwrap())).unwrap();
    let result = cli().arg("mount").arg(config).arg(&mount).output().unwrap();
    assert!(!result.status.success());
    assert!(String::from_utf8_lossy(&result.stderr).contains("separate local trees"));
    assert!(!token.exists());
}

/// The packaged Linux example must pass `config-check` both as shipped and with
/// every commented default (and the optional cache table) uncommented, so the
/// documented defaults stay valid syntax for this binary.
#[test]
fn packaged_example_config_checks_as_shipped_and_with_defaults_uncommented() {
    let shipped = include_str!("../../../packaging/linux/config.example.toml");
    let dir = tempfile::tempdir().unwrap();
    // Escape backslashes: a Windows temp path goes inside a TOML basic string.
    let cache = dir
        .path()
        .join("cache")
        .to_string_lossy()
        .replace('\\', "\\\\");
    let uncommented = uncomment_example_entries(shipped)
        .replace("/home/YOUR-USER/.cache/s3drive/default", &cache);
    assert_ne!(uncommented, shipped);
    for (name, text) in [("shipped.toml", shipped), ("defaults.toml", &uncommented)] {
        let path = dir.path().join(name);
        std::fs::write(&path, text).unwrap();
        let result = cli().arg("config-check").arg(&path).output().unwrap();
        let stderr = String::from_utf8_lossy(&result.stderr);
        assert!(result.status.success(), "{name}: {stderr}");
    }
}

/// Uncomment `# key = value` entries and `# [table]` headers, leaving prose comments.
fn uncomment_example_entries(text: &str) -> String {
    text.lines()
        .map(uncomment_example_line)
        .collect::<Vec<_>>()
        .join("\n")
}

/// Return the entry or table header inside one commented example line, else the line itself.
fn uncomment_example_line(line: &str) -> &str {
    let Some(body) = line.strip_prefix("# ") else {
        return line;
    };
    let is_table = body.starts_with('[') && body.ends_with(']');
    let is_entry = body
        .split_once(" = ")
        .is_some_and(|(key, _)| key.bytes().all(|b| b.is_ascii_lowercase() || b == b'_'));
    if is_table || is_entry { body } else { line }
}
