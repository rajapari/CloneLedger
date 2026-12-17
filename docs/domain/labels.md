# Labels

`POST /labels` renders labels for locations (including hoods and shelves), worker badges, mother
stock, media batches and lots. Use `copies` to print one lot label per vessel. Dispatch labels
follow with the dispatch module.

| Format | Size | For |
|---|---|---|
| `zpl` | 50 x 25 mm at 203 dpi | Thermal printers that speak ZPL |
| `pdf` | A4 sheet, 3 x 8 labels of 70 x 37 mm, no gaps | Laser printers. Print at 100%, not "fit to page" |

Set `CLONELEDGER_TRACE_BASE_URL` before printing for real use. The address is part of every QR
code and cannot be changed once the label is on a vessel.

## Label stock

Labels must survive wipes with 70% ethanol and the humidity of a growth room. Start with a
synthetic film (polypropylene or polyester) with a permanent acrylic adhesive, printed by thermal
transfer with a full resin ribbon. Avoid paper and direct thermal stock: ethanol and heat blur
them. Laser-printed paper sheets are only for trying things out.

No stock has been tested yet. Before ordering in quantity, print ten labels, wipe each one twenty
times with 70% ethanol, leave them on vessels in the growth room for four weeks, and scan them.

Apply lot and batch labels after autoclaving, or on the lid.
