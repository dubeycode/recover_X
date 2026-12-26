# 20 – Commercial licensing

**State: nothing implemented. Phase 10.**

## Public code and selling

The owner chose the **PolyForm Noncommercial License 1.0.0** (ADR-008).

- Everyone may read, use, change and share the code for noncommercial purposes. Commercial use, for example by a repair
  shop, needs a licence from the owner. That is what the paid editions sell.
- The licence is a legal barrier, not a technical one: the code is public, so a licence check can be removed. Signed
  installers, support and services remain the practical reasons to pay.
- Certain organizations (charities, schools, public research, public safety and health, government) may use RecoverX for
  free, whatever their funding. The Technician and Enterprise editions cannot count on them.
- Selling needs the rights to all code. [CONTRIBUTING.md](../CONTRIBUTING.md#licence-of-contributions) therefore asks
  contributors for the right to license their work commercially. Have this text checked by a lawyer before the first
  outside contribution is merged.
- PySide6 is used under the LGPL: an installer includes the licence texts and lets users replace the Qt libraries. Qt
  add-ons that are only available under the GPL (such as Qt Charts) must not be used or shipped.
- `adb.exe` is not bundled today. Its redistribution terms must be checked before it is.
- Commercial terms, a price list and a contact address do not exist yet.

## Offline licence

A licence file holds edition, features, expiry, activation limit, device identifier and grace period, signed by the
server (Ed25519). The app contains only the public key. Rules: a running recovery is never stopped by a licence check;
an expired licence still allows viewing and exporting results already recovered; the device identifier is a salted
hash. A local check can be patched out by a determined user; the design accepts that.

## Editions

Free, Personal, Pro, Technician and Enterprise as in the directive. Features and prices come from the backend.
**Free must show the validation result honestly before purchase**, including "damaged" and "cannot be checked".
