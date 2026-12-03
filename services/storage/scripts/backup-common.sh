valid_database_name() {
    case "$1" in ''|*[!a-z0-9_]*|[0-9]*) return 1 ;; esac
    [ "${#1}" -le 63 ]
}

verify_backup() {
    [ -f "$1" ] && [ -f "$1.sha256" ] || return 1
    expected=$(cut -d ' ' -f 1 "$1.sha256")
    actual=$(sha256sum "$1") || return 1
    actual=${actual%% *}
    [ "$expected" = "$actual" ] || return 1
    pg_restore --list "$1" >/dev/null 2>&1
}
