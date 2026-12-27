#!/usr/bin/env bash
set -Eeuo pipefail

workspace="${SW_SMOKE_WORKSPACE:-/root/.wine/drive_c}"
outdir="${SW_SMOKE_OUTDIR:-/ci-smoke/output}"
language_directory="${SW_LANGUAGE_RESOURCE_DIR:?SW_LANGUAGE_RESOURCE_DIR is required}"
expected_language="${SW_SOLIDWORKS_LANGUAGE:?SW_SOLIDWORKS_LANGUAGE is required}"

test -d "${workspace}/Program Files/SOLIDWORKS/lang/${language_directory}"

font_substitutes="$(
    wine reg query \
        'HKLM\Software\Microsoft\Windows NT\CurrentVersion\FontSubstitutes' \
        /v 'MS Shell Dlg'
)"
grep -Eq 'MS Shell Dlg[[:space:]]+REG_SZ[[:space:]]+Tahoma' \
    <<<"${font_substitutes}" || {
        echo 'Localized image did not preserve MS Shell Dlg -> Tahoma.' >&2
        printf '%s\n' "${font_substitutes}" >&2
        exit 1
    }

font_links="$(wine reg query 'HKLM\Software\Microsoft\Windows NT\CurrentVersion\FontLink\SystemLink')"
noto_link='NotoSansCJK-Regular.ttc,Noto Sans CJK SC'
for face in Tahoma 'Tahoma Bold' 'Segoe UI' 'Segoe UI Bold'; do
    grep -Eiq "^[[:space:]]*$face[[:space:]]+REG_MULTI_SZ[[:space:]]+$noto_link" <<< "$font_links" || {
        echo "Localized image lost the preferred Noto Sans CJK SC fallback for $face." >&2
        exit 1
    }
done

status_json="$(swcli daemon status --json)"
actual_language="$(
    python3 -c 'import json, sys; print(json.load(sys.stdin)["result"]["host"]["language"])' \
        <<<"${status_json}"
)"
if [ "${actual_language}" != "${expected_language}" ]; then
    printf 'Expected SOLIDWORKS language %s, got %s\n' \
        "${expected_language}" "${actual_language}" >&2
    exit 1
fi

swcli document open \
    "${workspace}/users/Public/Documents/SOLIDWORKS/SOLIDWORKS 2025/samples/learn/Paper Airplane.SLDPRT" --json
swcli document export "${outdir}/Paper Airplane.STEP" --json
swcli document close --discard --json
swcli daemon stop --json

test -s "${outdir}/Paper Airplane.STEP"
