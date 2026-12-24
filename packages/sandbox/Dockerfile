# SPEDA Sandbox — the isolated Kali development lab SPEDA runs commands in.
#
# Keep the Kali base but deliberately avoid kali-linux-headless: the sandbox is
# for everyday coding, data, and document work, while Forge's dedicated security
# Cell owns the large security toolchain. A job can install a specialist package
# inside this isolated container when it actually needs one.
#
# Isolation contract is unchanged from before: no host mounts (only its own
# workspace + home volumes), no secrets, resource-limited, reachable only on the
# internal Docker network. The stdlib exec server (server.py) is untouched.
ARG KALI_IMAGE=kalilinux/kali-rolling
FROM ${KALI_IMAGE}

# The default Kali source uses a geo-redirector. A single unhealthy mirror can
# therefore break an otherwise reproducible build (for example, by presenting
# an invalid TLS certificate). Use Kali's official download backend directly;
# callers can still select a private/nearby mirror with --build-arg.
ARG KALI_APT_MIRROR=https://kali.download/kali

# Compact development baseline. It intentionally excludes desktop/X11 software,
# scanners, password tools, Metasploit, and language runtimes agents can add only
# when needed. Python data/document libraries remain preinstalled so established
# report and file-generation work keeps working without a network install.
#
# Pin KALI_IMAGE (e.g. kalilinux/kali-rolling:2025.4) for a reproducible build.
RUN export DEBIAN_FRONTEND=noninteractive \
    && find /etc/apt -type f \( -name '*.list' -o -name '*.sources' \) \
        -exec sed -i "s|https\?://http\.kali\.org/kali|${KALI_APT_MIRROR}|g" {} + \
    # The rolling base can ship without a current CA bundle. Bootstrap only
    # that bundle without TLS peer checks; signed repository metadata and
    # package hashes are still verified by APT's baked-in Kali archive key.
    && apt-get -o Acquire::Retries=3 -o Acquire::https::Verify-Peer=false update \
    && apt-get -o Acquire::https::Verify-Peer=false install -y --no-install-recommends ca-certificates \
    # From this point onward every index and package request verifies TLS.
    && apt-get -o Acquire::Retries=3 update \
    && apt-get install -y --no-install-recommends \
        # Everyday shell and source-control tools.
        curl wget git openssh-client jq ripgrep fd-find \
        file less nano vim-tiny unzip zip poppler-utils \
        # Build, Python, JavaScript, Go, and local-data essentials.
        build-essential pkg-config make cmake \
        python3 python3-pip python3-venv python-is-python3 pipx golang-go \
        nodejs npm sqlite3 \
        # Python data/document libs (kept from the pre-Kali image so document
        # generation still needs no install). Installed via apt, not pip, so we
        # never fight Debian's PEP-668 externally-managed marker.
        python3-requests python3-pandas python3-numpy python3-matplotlib \
        python3-openpyxl python3-docx python3-pptx \
        # PDFs are designed in HTML/CSS and printed with WeasyPrint. ReportLab is
        # left out on purpose: the owner does not want documents drawn with it.
        weasyprint \
        # Office rendering for document review: LibreOffice without its GUI, and
        # fonts metric-compatible with Calibri, Cambria, Arial and Times New Roman
        # so an owner's DOCX lays out on the same lines it does in Word. DejaVu
        # and Noto cover Turkish letters everywhere else.
        libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
        fonts-dejavu fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea fonts-noto-core \
    && ln -sf "$(command -v fdfind)" /usr/local/bin/fd \
    && rm -rf /var/lib/apt/lists/*

# pip stays usable at runtime: this is an isolated throwaway container, so
# allowing global `pip install` (which PEP-668 would otherwise refuse) is exactly
# the "install whatever you need" behavior a lab wants.
ENV PIP_BREAK_SYSTEM_PACKAGES=1 \
    PIP_ROOT_USER_ACTION=ignore \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# The document studio. Scripts the backend calls live in /opt/studio, and the
# JavaScript libraries that write native Office files are installed there:
# pptxgenjs (decks with real charts, tables and layouts) and docx (Word files
# with styles, numbering, headers and tables). NODE_PATH lets any job's script
# require them without a per-job npm install.
COPY studio /opt/studio
RUN npm install --prefix /opt/studio --omit=dev --no-audit --no-fund pptxgenjs docx \
    && npm cache clean --force
ENV NODE_PATH=/opt/studio/node_modules

# Docling reads PDF layout (columns, headings, tables) for pages the agent asks
# about. It needs PyTorch, so it gets its own CPU-only virtualenv, and its
# models are fetched at build time. It is optional: if this layer cannot be
# built, layout reading falls back to the backend's own table extraction.
RUN (python3 -m venv /opt/docling \
     && /opt/docling/bin/pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu docling \
     && /opt/docling/bin/docling-tools models download) \
    || (rm -rf /opt/docling && echo "Docling unavailable; PDF layout falls back to table extraction")

# A persona's SSH keys come with each of its commands in a throwaway ssh-agent
# (server.py). Non-interactive commands cannot answer a host-key prompt, so a
# host seen for the first time is remembered (in the persistent /root volume)
# and a changed host key still refuses the connection.
RUN printf 'Host *\n    StrictHostKeyChecking accept-new\n' > /etc/ssh/ssh_config.d/10-speda.conf

WORKDIR /workspace
ENV SANDBOX_WORKSPACE=/workspace SANDBOX_PORT=9000

COPY server.py /srv/server.py

EXPOSE 9000
CMD ["python3", "/srv/server.py"]
