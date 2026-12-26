# syntax=docker/dockerfile:1
# DockerSW: SolidWorks 官方原版静默预装镜像
# 在 sw-runtime 上挂载官方安装介质，生成不含 SWCLI 的稳定安装层
ARG RUNTIME_IMAGE=sw-runtime:local
FROM ${RUNTIME_IMAGE} AS sw-preinstalled

LABEL maintainer="YJBeetle"
LABEL description="Private SolidWorks headless container with official installation"

ARG SW_LICENSE_SERVER=""

# 只向 BuildKit 传入安装阶段所需的官方目录。
# Toolbox 是核心 MSI InstallFinalize 的必需输入；VBA 保留完整官方 MSI/CAB
# 目录并在主程序前安装；dotNetFx 用于补齐 Wine WPF 主题。
RUN --mount=type=secret,id=sw_serial,env=SW_SERIAL_SOLIDWORKS \
    --mount=type=bind,from=sw-data,target=/mnt/sw-media/swwi/data \
    --mount=type=bind,from=sw-toolbox,target=/mnt/sw-media/Toolbox \
    --mount=type=bind,from=sw-login,target=/mnt/sw-media/swloginmgr \
    --mount=type=bind,from=sw-vcredist,target=/mnt/sw-media/PreReqs/VCRedist17 \
    --mount=type=bind,from=sw-vba,target=/mnt/sw-media/PreReqs/VBA,ro \
    --mount=type=bind,from=sw-dotnet,target=/mnt/sw-media/PreReqs/dotNetFx \
    SW_LICENSE_SERVER="${SW_LICENSE_SERVER}" \
    sw-install \
        --media /mnt/sw-media \
        --log-dir /var/log/sw-install && \
    test -f "$WINEPREFIX/.dockersw-exe" && \
    system32="$WINEPREFIX/drive_c/windows/system32" && \
    { test ! -f "$system32/wbemprox.dll" || cmp "$system32/wbemprox.dll" "$system32/wbem/wbemprox.dll"; } && \
    rm -rf /var/log/sw-install

# 复用固定 SWCLI 的离线清点，不启动 CAD，也不把校验脚本或报告带进安装层。
RUN --mount=type=bind,source=swcli/SWCLI/scripts/ci/verify-toolbox.py,target=/mnt/verify-toolbox.py,ro \
    --mount=type=tmpfs,target=/tmp/toolbox-check \
    python3 /mnt/verify-toolbox.py --inventory-only --require-toolbox \
        --wine-prefix "$WINEPREFIX" --output-dir /tmp/toolbox-check || \
    { jq '.error' /tmp/toolbox-check/toolbox.json >&2; exit 1; }

# SOLIDWORKS 模板、资源与 PDF 导出使用的基础字体属于预安装环境，所有语言层和
# 后续可执行镜像均从这里继承。安装脚本与清单只在构建时挂载，不进入镜像。
RUN --mount=type=bind,source=preinstall/install-fonts.sh,target=/mnt/install-fonts.sh,ro \
    --mount=type=bind,source=preinstall/font-manifests/solidworks-fonts.tsv,target=/mnt/solidworks-fonts.tsv,ro \
    --mount=type=bind,from=solidworks-fonts,target=/mnt/solidworks-fonts,ro \
    bash /mnt/install-fonts.sh \
        /mnt/solidworks-fonts \
        /mnt/solidworks-fonts.tsv \
        solidworks

# 公司设计使用的便利字体同样属于预安装环境，但保持为独立、靠后的字体层。
RUN --mount=type=bind,source=preinstall/install-fonts.sh,target=/mnt/install-fonts.sh,ro \
    --mount=type=bind,source=preinstall/font-manifests/solidworks-custom-fonts.tsv,target=/mnt/solidworks-custom-fonts.tsv,ro \
    --mount=type=bind,from=solidworks-custom-fonts,target=/mnt/solidworks-custom-fonts,ro \
    bash /mnt/install-fonts.sh \
        /mnt/solidworks-custom-fonts \
        /mnt/solidworks-custom-fonts.tsv \
        solidworks-custom

LABEL io.yjbeetle.dockersw.fonts.solidworks="Arial Unicode MS, SimSun, Segoe UI" \
      io.yjbeetle.dockersw.fonts.custom="DengXian, Microsoft YaHei, OCR A, SWTxt, SWLink"

ENV SW_LICENSE_SERVER=
