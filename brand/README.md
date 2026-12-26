# Farezy brand files

The mark is a speech bubble whose smile is the trail of a plane taking off: talk, easy, travel.
Tagline: **Low fares made easy. Just ask.**

| File | Use |
| --- | --- |
| `farezy-logo.svg` / `.png` | Main logo, light backgrounds |
| `farezy-logo-dark.svg` / `.png` | Main logo, dark backgrounds |
| `farezy-logo-tagline.svg` / `.png`, `farezy-logo-tagline-dark.svg` | Logo with the tagline |
| `farezy-mark.svg` / `.png`, `farezy-mark-dark.svg` | Bubble only, 24 px and larger |
| `favicon.svg`, `favicon.ico`, `favicon-32.png` | Browser tab; simplified to stay clear at 16 px |
| `app-icon.svg`, `app-icon-192.png`, `app-icon-512.png`, `apple-touch-icon.png` | Phone home screen; square, because the phone rounds the corners |
| `social-preview.png` | GitHub social preview (Settings > General > Social preview) |

| Colour | Hex | Use |
| --- | --- | --- |
| Teal | `#00595C` | Bubble, "Fare", text on light |
| Marigold | `#FFB72B` | Plane, app icon, "zy" on dark. Not for text on white |
| Orange | `#D94F04` | "zy" on light |
| Cream | `#FFF6E3` | Soft background |

The lettering is Baloo 2 (SIL Open Font License), converted to outlines, so no font needs installing.

To show the logo in the main README, in both GitHub themes:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/farezy-logo-tagline-dark.svg">
  <img src="brand/farezy-logo-tagline.svg" alt="Farezy. Low fares made easy. Just ask." width="420">
</picture>
```
