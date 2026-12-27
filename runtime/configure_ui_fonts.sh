#!/usr/bin/env bash
set -euo pipefail

FONTS_KEY='HKLM\Software\Microsoft\Windows NT\CurrentVersion\Fonts'
SUBSTITUTES_KEY='HKLM\Software\Microsoft\Windows NT\CurrentVersion\FontSubstitutes'
SYSTEM_LINK_KEY='HKLM\Software\Microsoft\Windows NT\CurrentVersion\FontLink\SystemLink'
UNISCRIBE_FALLBACK_KEY='HKCU\Software\Wine\Uniscribe\Fallback'
HAN_SCRIPT_TAG='696e6168' # OpenType 的 hani 脚本标签。
NOTO_LINK='NotoSansCJK-Regular.ttc,Noto Sans CJK SC'

if font_registry="$(wine reg query "${FONTS_KEY}" /s)"; then
    :
else
    query_status=$?
    printf '[DockerSW][FAIL] stage=runtime-fonts operation=reg-query exit=%s key=%s\n' \
        "${query_status}" "${FONTS_KEY}" >&2
    printf '%s\n' "${font_registry}" >&2
    exit "${query_status}"
fi
# grep -q 会提前关闭管道；在 pipefail 下，大字体列表可能使 printf 以
# SIGPIPE 退出，从而把已登记的字体误报为缺失。直接输入避免这个竞态。
grep -Fq 'NotoSansCJK-Regular.ttc' <<< "${font_registry}" \
    || { echo '[DockerSW][ERROR] Wine 未登记 Noto Sans CJK 字体' >&2; exit 1; }

# Wine 按具体字面名称查找回退链，粗体需要独立配置。一次读取整组，
# 避免把注册表查询失败误判成尚未配置的字面。
font_links="$(wine reg query "${SYSTEM_LINK_KEY}" | tr -d '\r')"
for face in Tahoma 'Tahoma Bold' 'Segoe UI' 'Segoe UI Bold'; do
    links="$(sed -nE "s/^[[:space:]]*$face[[:space:]]+REG_MULTI_SZ[[:space:]]+(.*)$/\1/ip" <<< "$font_links")"
    case "$links" in
        "$NOTO_LINK"|"$NOTO_LINK\\0"*) continue ;;
        '') links="$NOTO_LINK" ;;
        *) links="$NOTO_LINK\\0$links" ;;
    esac
    wine reg add "$SYSTEM_LINK_KEY" /v "$face" /t REG_MULTI_SZ /d "$links" /f >/dev/null
    verified="$(wine reg query "$SYSTEM_LINK_KEY" /v "$face")"
    grep -Fq "$links" <<< "$verified" \
        || { echo "[DockerSW][ERROR] $face 字体回退链写入后校验失败" >&2; exit 1; }
done

# 只重定向对话框别名，不替换工程图显式指定的字体。
wine reg add "${SUBSTITUTES_KEY}" /v 'MS Shell Dlg' /t REG_SZ /d Tahoma /f >/dev/null
wine reg add "${SUBSTITUTES_KEY}" /v 'MS Shell Dlg 2' /t REG_SZ /d Tahoma /f >/dev/null

# 下拉框等使用 Uniscribe 的控件有独立的汉字回退设置。
if wine reg query "${UNISCRIBE_FALLBACK_KEY}" /v "${HAN_SCRIPT_TAG}" >/dev/null 2>&1; then
    :
else
    query_status=$?
    [ "${query_status}" -eq 1 ] || exit "${query_status}"
    wine reg add "${UNISCRIBE_FALLBACK_KEY}" /v "${HAN_SCRIPT_TAG}" \
        /t REG_SZ /d 'Noto Sans CJK SC' /f >/dev/null
fi

echo '[DockerSW] 已配置 Noto Sans CJK SC 作为 Windows 界面的中文缺字回退。'
