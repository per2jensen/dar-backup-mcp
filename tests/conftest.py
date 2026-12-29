# SPDX-FileCopyrightText: 2027-2027 Per Jensen
# SPDX-License-Identifier: GPL-3.0-or-later

import os

# Enable the optional debug tools for tests so the stream_test e2e coverage
# still exercises the registered HTTP/2 streaming tool.
os.environ["DAR_BACKUP_MCP_ENABLE_DEBUG_TOOLS"] = "1"
