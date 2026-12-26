#!/usr/bin/env bash
set -euo pipefail

# 仅 -cli 镜像包含此层。安装了 SOLIDWORKS 时预热 SWCLI daemon；
# sw-runtime 没有商业程序，因此直接跳过并保留完整 CLI 客户端能力。
if [ "${SOLIDWORKS_INSTALLED:-false}" != true ]; then
    echo "[DockerSW] 当前镜像未安装 SOLIDWORKS，跳过 SWCLI daemon 预热"
else
    SWCLI_ENDPOINT="${SWCLI_ENDPOINT:-127.0.0.1:18495}"
    SWCLID_START_TIMEOUT="${SWCLID_START_TIMEOUT:-300}"
    VNC_ENABLE="${VNC_ENABLE:-false}"
    SWCLID_VISIBLE="${SWCLID_VISIBLE:-${VNC_ENABLE}}"
    if ! [[ "${SWCLID_START_TIMEOUT}" =~ ^[0-9]+([.][0-9]+)?$ ]] || \
        ! jq -en --arg value "${SWCLID_START_TIMEOUT}" \
            '$value | tonumber | . <= 3600' >/dev/null; then
        echo "[DockerSW][ERROR] SWCLID_START_TIMEOUT 必须是 0–3600 秒的非负数，当前值: ${SWCLID_START_TIMEOUT}" >&2
        exit 1
    fi
    # Wine 的 COM 激活必须等到同一次启动注册 class factory；外层延长等待不够。
    export WINE_SOLIDWORKS_STARTUP_TIMEOUT="${SWCLID_START_TIMEOUT}"
    SWCLID_START_ARGS=(
        daemon start
        --endpoint "${SWCLI_ENDPOINT}"
        --startup-timeout "${SWCLID_START_TIMEOUT}"
        --json
    )
    case "${SWCLID_VISIBLE}" in
        1|true|TRUE|True|yes|YES|Yes|on|ON|On) SWCLID_START_ARGS+=(--visible) ;;
        0|false|FALSE|False|no|NO|No|off|OFF|Off) ;;
        *)
            echo "[DockerSW][ERROR] SWCLID_VISIBLE 必须是 true/false、1/0、yes/no 或 on/off，当前值: ${SWCLID_VISIBLE}" >&2
            exit 1
            ;;
    esac
    echo "[DockerSW] 正在启动并等待 SWCLI daemon 与 SOLIDWORKS 就绪..."
    SWCLID_START_OUTPUT="$(mktemp "${TMPDIR:-/tmp}/swclid-start.XXXXXX")"
    cleanup_swclid_start_files() {
        rm -f "${SWCLID_START_OUTPUT}" || :
        if [ -z "${SWCLID_RUNTIME_LOG_DIR:-}" ]; then
            rm -f "${SWCLID_START_ERROR:-}" || :
        fi
    }
    trap cleanup_swclid_start_files EXIT
    if [ -n "${SWCLID_RUNTIME_LOG_DIR:-}" ]; then
        if mkdir -p -- "${SWCLID_RUNTIME_LOG_DIR}"; then
            :
        else
            SWCLID_LOG_DIRECTORY_EXIT=$?
            printf '[DockerSW][ERROR] 无法创建 SWCLI runtime 日志目录: %s\n' \
                "${SWCLID_RUNTIME_LOG_DIR}" >&2
            exit "${SWCLID_LOG_DIRECTORY_EXIT}"
        fi
        SWCLID_START_ERROR="$(mktemp -- "${SWCLID_RUNTIME_LOG_DIR%/}/swclid-start-error.XXXXXX")"
        echo "[DockerSW] SWCLI runtime stderr log: ${SWCLID_START_ERROR}"
    else
        SWCLID_START_ERROR="$(mktemp "${TMPDIR:-/tmp}/swclid-start-error.XXXXXX")"
    fi
    if DOCKERSW_WINE_STDERR="$SWCLID_START_ERROR" swcli "${SWCLID_START_ARGS[@]}" \
        >"${SWCLID_START_OUTPUT}" 2>>"${SWCLID_START_ERROR}"; then
        if jq -e '.success == true and .result.health.host_connected == true' \
            "${SWCLID_START_OUTPUT}" >/dev/null; then
            cleanup_swclid_start_files
            trap - EXIT
            echo "[DockerSW] SWCLI daemon 与 SOLIDWORKS 已就绪: ${SWCLI_ENDPOINT}"
        else
            echo "[DockerSW][ERROR] SWCLI daemon 已响应，但 SOLIDWORKS 宿主未连接:" >&2
            cat "${SWCLID_START_ERROR}" >&2
            cat "${SWCLID_START_OUTPUT}" >&2
            exit 1
        fi
    else
        SWCLID_START_EXIT=$?
        echo "[DockerSW][ERROR] SWCLI daemon 或 SOLIDWORKS 启动失败:" >&2
        cat "${SWCLID_START_ERROR}" >&2
        cat "${SWCLID_START_OUTPUT}" >&2
        exit "${SWCLID_START_EXIT}"
    fi
fi

if [ "$#" -gt 0 ]; then
    echo "[DockerSW] 容器初始化完成"
    exec "$@"
else
    echo "[DockerSW] 容器就绪。使用 'swcli' 执行建模、检查与导出。"
    exec /bin/bash
fi
