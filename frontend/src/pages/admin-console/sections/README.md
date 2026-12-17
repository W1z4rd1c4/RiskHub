# frontend/src/pages/admin-console/sections

## Purpose

Extracted Admin Console section and panel components used by `frontend/src/pages/AdminConsolePage.tsx`.

## Contents

- `AdminConsoleAuditPanels.tsx`
- `AdminConsoleOpsPanels.tsx`
- `IntegrationPanel.tsx` for the private workspace registration and installation controls
- `audit/` - focused audit log and log rotation modules re-exported through `AdminConsoleAuditPanels.tsx`
- `ops/` - focused operational panel modules re-exported through `AdminConsoleOpsPanels.tsx`

## Notes

Keep page-level behavior in `frontend/src/pages/AdminConsolePage.tsx`; keep section files focused on panel rendering and local panel interactions.
