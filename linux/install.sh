#!/bin/bash
# Install DiscSteward for the current user. No root needed; run again to update.
#   linux/install.sh /path/to/jellyfin/movies [folder MakeMKV rips into]
set -euo pipefail
library=$(realpath -e "${1:?Usage: linux/install.sh MOVIE_LIBRARY [RIP_FOLDER]}")
rips=$(realpath -e "${2:-$library}")
app=$(cd "$(dirname "$0")/.." && pwd)
bin="$HOME/.local/bin"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
menu="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

for tool in python3 ffprobe makemkvcon eject; do
    command -v "$tool" >/dev/null || { echo "Missing: $tool" >&2; exit 1; }
done
mkdir -p "$bin" "$units" "$menu"

printf '#!/bin/bash\nexec python3 "%s/discsteward-ui.py" "$@"\n' "$app" > "$bin/discsteward"
printf '#!/bin/bash\nPYTHONPATH="%s/src" exec python3 -m bluray_map.autosort "$@"\n' "$app" > "$bin/discsteward-sort"
chmod +x "$bin/discsteward" "$bin/discsteward-sort"

cat > "$menu/discsteward.desktop" <<END
[Desktop Entry]
Type=Application
Name=DiscSteward
Comment=Identify and sort disc rips
Exec="$bin/discsteward"
Icon=$app/assets/discsteward-icon.png
Categories=AudioVideo;Video;
END

cat > "$units/discsteward-sort.service" <<END
[Unit]
Description=Sort finished MakeMKV movie rips for Jellyfin

[Service]
ExecStart="$bin/discsteward-sort" watch "$rips" --library "$library"
Restart=on-failure
RestartSec=30
Nice=10

[Install]
WantedBy=default.target
END
systemctl --user daemon-reload

echo "Installed. To sort rips automatically: systemctl --user enable --now discsteward-sort"
python3 -c 'import tkinter' 2>/dev/null || echo "The desktop window also needs: sudo apt install python3-tk"
