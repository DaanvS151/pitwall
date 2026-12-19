#!/bin/sh
# Read-only: markup around the sidebar header logo / name.
cd /app/build/_app/immutable
grep -rho -E '.{0,420}static/favicon\.png[^`"]{0,40}["`][^>]{0,200}rounded-full.{0,500}' . 2>/dev/null | head -2
echo
echo "=== ids near sidebar"
grep -rho -E 'id="sidebar[^"]*"|id="sidebar-[a-z-]+"' . 2>/dev/null | sort | uniq -c | head -20
