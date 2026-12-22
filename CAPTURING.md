# Capturing Your Recipe Box

A few small habits while photographing or scanning your recipe cards make a huge difference in how accurately RecipeBoxer pairs fronts with backs, groups multi-card recipes, and reads faded handwriting.

You don't need studio gear or a paid scanning app—in fact, your phone's regular camera app works better than almost every document scanner on the market. This guide covers the universal ground rules first, then device-specific tips for Google Pixel, Samsung Galaxy, other Android phones, iPhones, and flatbed/sheetfed scanners, plus the safest ways to move photos onto your computer.

- [Quick-Start Golden Rules](#quick-start-golden-rules)
- [Google Pixel Phones (Pixel 9-11 & Fold)](#google-pixel-phones-pixel-9-11--fold)
- [Samsung Galaxy Phones](#samsung-galaxy-phones)
- [Other Android Phones (OnePlus, Motorola, etc.)](#other-android-phones-oneplus-motorola-etc)
- [iPhone](#iphone)
- [Flatbed & Sheetfed Scanners](#flatbed--sheetfed-scanners)
- [Getting Photos onto Your Computer Without Losing Timestamps](#getting-photos-onto-your-computer-without-losing-timestamps)
- [For Power Users: Checking EXIF Tags & Converting HEIC](#for-power-users-checking-exif-tags--converting-heic)

---

## Quick-Start Golden Rules

These apply whether you are shooting on a phone or scanning on a flatbed:

- **Use standard JPEG—not HEIC or RAW.** RecipeBoxer works best with standard JPEG images (PNG and WebP also work). It does **not** currently open Apple/Android HEIC/HEIF files or camera RAW (DNG) files, so switch your phone to JPEG before you start a big box.
- **Shoot on a plain, matte dark surface.** Lay cards on a charcoal desk mat, a sheet of matte black or dark gray poster board, or plain dark wood. Avoid white or cream countertops (off-white cards blend right in), glossy tables (glare), and busy granite, marble, or patterned placemats. A plain dark backdrop makes card edges effortless to find.
- **Leave a small border around all four sides.** Frame each card so about 5–10% of the dark backdrop shows around every edge, and keep fingers off the corners. Don't zoom in so tight that you clip the edges—worn corners and the card's exact shape are some of the strongest clues RecipeBoxer uses to match a front to its back.
- **Use even, diffused light and turn the flash off.** Soft daylight near a window (out of direct sun) or two balanced lamps angled from the sides works great. Avoid a single harsh bulb right overhead—it throws your phone's shadow across the card and creates shiny hot spots on glossy magazine clippings.
- **Keep your height, angle, and lighting steady between front and back.** Hold the camera flat and parallel to the table (turn on your camera's on-screen leveler). When you flip a card over, shoot the back from the same height and under the same light. Consistent lighting keeps paper colors matching accurately, and steady framing helps RecipeBoxer align stains, ruling lines, and faint ink bleeding through from the other side.
- **Shoot front, then back right away (within 30 seconds).** The easiest rhythm for any mixed recipe box is **Card 1 front → flip → Card 1 back**, ideally within 3–15 seconds (and under 30 seconds), then move on to the next card. If you need a coffee break, pause *between* recipes—not between the front and back of the same card. In RecipeBoxer, pick **Sequential (Front → Back)** as your Scan Order so those tight back-to-back timestamps give an extra hint that two sides belong together.
  - *Alternative for uniform two-sided stacks:* If every card in a stack has writing on both sides, you can shoot all fronts in order, flip the stack, and shoot all backs in order (forward or reversed). Keep single-sided cards out of that batch, and pick **Split Stack** or **Split Stack Reversed** in RecipeBoxer.
- **Skip document scanner apps.** Apps like Adobe Scan, Google Drive Scan, Genius Scan, vFlat, and PhotoScan (plus the now-retired Microsoft Lens) are built to make office paperwork look like crisp black-and-white PDFs. They auto-crop borders, bleach out paper color, erase stains and faint bleed-through, and replace or strip the original camera timestamp. RecipeBoxer relies on all of those natural details—use your phone's built-in Camera app instead.
- **Open books, notebooks, and loose clippings:**
  - *Two-page cookbook or notebook spreads:* Shoot **one page per photo** rather than one distant shot of both pages together. You'll get sharper handwriting and less spine shadow. If a recipe continues onto the facing page, shoot the left page and then the right page right away.
  - *Loose newspaper or magazine clippings:* Shoot **one clipping per photo** so each gets full resolution and clean borders.
  - *One page with several short recipes:* Don't take screenshots or manually crop it yourself—just shoot the full page flat, sharp, and right-side up, and let RecipeBoxer split the recipes during review.

---

## Google Pixel Phones (Pixel 9-11 & Fold)

Modern Google Pixel phones (the Pixel 9, 10, and 11 families, including Pro and Pro Fold models) make working through a recipe box refreshingly straightforward. Pixel Camera shoots standard JPEG out of the box, has sharp main sensors, and includes an overhead alignment guide built right into the viewfinder.

### Best Lens & Zoom
- **Index cards (3×5, 4×6, 5×7) → `2x` zoom on the main lens.** Using `2x` crops into the center of the main sensor, which keeps edges sharp, cuts down wide-angle distortion, lets you hold the phone comfortably higher (no phone shadow over the card), and helps keep the camera from jumping into Macro mode. *(On the standard Pixel 10, `2x` is a standard digital crop rather than an optical-quality sensor crop—still fine for most cards, or step a touch closer at `1x` for tiny pencil notes.)*
- **Full cookbook pages or large sheets → `1x` on the main lens.**
- **Skip `0.5x` ultrawide and `5x` telephoto.** The ultrawide lens is softer and noisier indoors with curved edges, and the `5x` lens needs far too much height overhead and struggles in indoor light.

### Pixel Camera Settings
Pixel Camera saves standard **12 MP JPEG** by default (it does not shoot HEIC for still photos), which is the sweet spot: plenty of detail to read tiny cursive and crop multi-recipe pages without bloated file sizes. Before you start a session, adjust these settings:

| Setting | Where to find it | Set to | Why |
| :--- | :--- | :--- | :--- |
| **Ultra HDR** | Settings > More settings > Advanced | **Off** | Stops per-shot HDR tone adjustments from shifting paper brightness between front and back. |
| **Rich color in photos** | Settings > More settings | **Off** | Keeps standard sRGB color so aged paper tones stay consistent. |
| **Macro Focus** | Camera quick settings | **Off** *(not Auto)* | Prevents surprise switches to a softer lens when you move closer to a card. |
| **Camera scan suggestions** | Settings > More settings | **Off** | Hides the "Scan document" pop-up so you never accidentally trigger a cropped, bleached scan. |
| **Top Shot / Motion Photos** | Camera quick settings | **Off** | Avoids extra video clips and prevents accidentally saving a lower-res burst frame. |
| **Flash** | Camera quick settings | **Off** | Prevents shiny hot spots and washed-out pencil writing. |
| **Camera Looks** *(Pixel 11)* | Camera quick settings | **Default / Natural** | Keeps color and contrast neutral from card to card. |
| **Framing hints** | Settings > More settings | **On** | Turns on the overhead alignment crosshairs—line up the two crosses to hold the phone dead flat. |
| **Grid type** | Settings > More settings | **3×3 or 4×4** | Helps you keep the same framing and margin around every card. |
| **RAW (DNG) / 50 MP** *(Pro & Fold)* | Pro settings | **Off / 12 MP** | RecipeBoxer doesn't open RAW files, and standard 12 MP JPEG is faster and cleaner. |
| **Save location** | Settings > More settings | **Off** *(optional)* | RecipeBoxer ignores GPS coordinates anyway. |

> [!TIP]
> **Keeping paper color steady:** Even with Pro controls on Pixel Pro and Pro Fold models, Pixel Camera doesn't permanently lock auto white balance across shots. Consistent indirect lighting and flipping cards right away is the simplest way to keep front and back paper tones matching. *(If you're shooting on a fixed, brightly lit copy stand and really want locked white balance, the open-source **Open Camera** app with Camera2 enabled lets you lock white balance manually.)*

### Model & Generation Callouts (Pixel 9 → 11)

| Model / Generation | What to know for recipe cards |
| :--- | :--- |
| **Pixel 9 series** *(9, 9 Pro, 9 Pro XL, 9 Pro Fold)* | **No built-in magnets**—add a MagSafe/Qi2 magnetic case (or use a spring clamp) for magnetic overhead stands. Standard Pixel 9 offers a clean `2x` optical-quality crop; Quick Share → AirDrop is supported via system update. |
| **Pixel 10 & 11 series** *(all models, incl. Fold)* | **Built-in Pixelsnap (Qi2) magnets** snap directly onto MagSafe/Qi2 overhead boom arms (or through a magnetic case), and Quick Share → AirDrop is built in. On **Pixel 10 standard**, `2x` is a standard digital crop (`1x` is sharpest for tiny writing); **Pixel 11 standard** restores a `2x` optical-quality crop and adds *Camera Looks* (leave on Default/Natural). |
| **Standard models** *(Pixel 9, 10, 11)* | Point-and-shoot only (no native Pro Controls menu), which keeps setup fast—just flip the standard toggles above and stay in 12 MP JPEG. |
| **Pro & Pro XL** *(9 / 10 / 11 Pro)* | Includes **Pro Controls** (keep RAW off and resolution at **12 MP**, not 50 MP). Be sure to set **Macro Focus → Off** so Auto Macro doesn't hop onto the ultrawide (or tele-macro on 10/11 Pro) when you move closer. |
| **Pro Fold** *(9 / 10 / 11 Pro Fold)* | **Best for a whole box:** keep the phone **folded** on an overhead magnetic stand (cover screen facing up, rear cameras pointing down; pair with a cheap Bluetooth shutter remote or 3-second timer). **Best for quick handheld sessions:** unfold the **8" inner display** as a giant viewfinder for spotting blurry cursive or clipped corners. *(Flex / Tabletop mode aims sideways, so it's only handy if cards are propped on an easel.)* |

### The Top-Down Orientation Trick
When any phone is held dead flat facing straight down, its gravity sensor sits in a dead zone and can randomly tag consecutive photos as rotated 90° or 180°. To keep every shot oriented the same way:
1. Hold the phone in one consistent direction (for example, landscape with the USB-C port on the right).
2. Tilt it slightly (~10°) for a moment until the camera icons settle into that orientation.
3. Lower it smoothly flat—without twisting—until the Framing Hints crosshairs line up, then shoot.

### Moving Photos from Pixel to Mac or Windows
- **Windows PC (USB or Quick Share):** Set your Pixel's USB mode to **File Transfer**, plug in, and copy straight out of `DCIM/Camera/` in File Explorer. Wirelessly, **Quick Share by Google** for Windows also transfers full originals over local Wi-Fi.
- **OpenMTP (Mac, USB, free):** Google discontinued its old Android File Transfer app for macOS, so OpenMTP is the easiest wired replacement. Set USB mode to **File Transfer**, plug into your Mac, and copy straight out of `DCIM/Camera/`. Fast and leaves original files and timestamps untouched.
- **macOS Image Capture (Mac, USB, built-in):** Set your Pixel's USB mode to **PTP / Photo Transfer** and import directly into a local folder—no extra software needed.
- **`adb pull -a /sdcard/DCIM/Camera/` (USB, power users):** Great for large batches if you already have Android Platform Tools installed; keeps every byte and file date intact.
- **LocalSend (Mac/Windows, Wi-Fi, free):** Install LocalSend on both your Pixel and computer. Open LocalSend on your Pixel and pick photos directly from `DCIM/Camera/`—do **not** send them through Android's Share sheet, which can scrub metadata.
- **Syncthing-Fork (Mac/Windows, Wi-Fi, hands-free):** Automatically mirrors a phone folder to your computer over local Wi-Fi. Use **Syncthing-Fork** (available via F-Droid or GitHub; the original official Syncthing Android app was retired).
- **Quick Share → macOS AirDrop (Mac, Wi-Fi):** Pixel 9, 10, and 11 can send directly to a Mac with no Mac app required—just set AirDrop on your Mac to *"Everyone for 10 minutes."* Direct transfers keep core camera EXIF dates, though macOS file creation dates may update to the transfer time; for large boxes where you want completely untouched files, USB or LocalSend is still the cleanest bet.

---

## Samsung Galaxy Phones

Samsung Galaxy phones—from the S24, S25, and S26 series to Z Fold and A-series models—capture crisp, detailed recipe card photos once you switch off a handful of One UI defaults (especially HEIF format and the automatic document scanner).

### Best Lens & Zoom
- **Index cards (3×5, 4×6, 5×7) → `2x` zoom on the main lens.** Using `2x` keeps card edges flat, lets you hold the phone comfortably higher without casting a shadow, and keeps large-sensor Galaxy cameras safely past their minimum focus distance.
- **Full cookbook pages or large sheets → `1x` on the main lens.**
- **Skip `0.5x` ultrawide, `3x`/`5x` telephoto, and dedicated Macro modes.** Ultrawide lenses soften corners indoors, telephoto lenses need too much height overhead, and dedicated 5 MP Macro modes on A-series phones have fixed focus and soft detail.

### One UI Camera Settings
Open the Camera app and tap the **Settings** gear (in One UI 7 and newer, tap the four-dot Quick Controls icon if the gear is tucked away). Adjust these before you start a session:

| Setting | Where to find it | Set to | Why |
| :--- | :--- | :--- | :--- |
| **High efficiency pictures** *(HEIF)* | Settings > Advanced picture options *(or Save options on some A-series)* | **Off** | Saves standard `.jpg` files instead of `.heic` so RecipeBoxer can read them directly. |
| **Scan documents and text** | Settings > Intelligent features *(or Intelligent optimization)* | **Off** | Stops the yellow "Scan" pop-up from auto-cropping, flattening, and bleaching your cards. |
| **Scene optimizer** | Settings > Intelligent optimization | **Off** | Prevents AI color boosts from shifting aged paper tones between front and back. *(Dropping Intelligent optimization from Maximum to **Medium** also dials back heavy sharpening.)* |
| **Focus enhancer** *(Ultra & 200 MP models)* | Yellow flower icon in viewfinder corner when close | **Off** | Keeps the camera on the crisp main lens instead of auto-switching to the softer ultrawide. |
| **Motion photo** | Viewfinder toolbar / Quick Controls | **Off** | Avoids embedded video clips and keeps clean standalone JPEGs. |
| **Flash** | Viewfinder toolbar / Quick Controls | **Off** | Prevents shiny hot spots and washed-out pencil writing. |
| **Composition guide / Grid & Level** | Settings > General > Composition guide *(One UI 7/8)* or Settings > Grid lines *(One UI 6.1)* | **Grid lines and level** *(or Grid lines On + Shot suggestions)* | Gives you a 3×3 framing grid plus a live overhead leveler so shots stay flat and consistent. |
| **RAW / Expert RAW** | Stay in standard **Photo** mode *(Pro mode: Advanced picture options > Pro mode picture format)* | **Off / JPEG** | RecipeBoxer doesn't open DNG/RAW files; standard 12 MP JPEG is faster and cleaner. |

> [!TIP]
> **Optional power-up for Galaxy S & Z models — Camera Assistant:** Samsung's free **Camera Assistant** add-on (available via the Galaxy Store or Good Lock) adds two handy switches for recipe boxes: turn **Auto lens switching → Off** so the phone never silently hops lenses at close range, and turn **2x crop zoom shortcut → On** for a one-tap lossless `2x` button on the main sensor.

### Model & Generation Callouts (S24 → S26, Z Fold & A-Series)

| Model / Generation | What to know for recipe cards |
| :--- | :--- |
| **Galaxy S24 / S25 / S26 Ultra** *(200 MP main)* | The large 200 MP sensor has a longer close-focus distance and shallower depth of field (especially at `f/1.4` on the S26 Ultra), which triggers **Focus enhancer** if you hover too close. Pull back slightly, shoot at **`2x`**, tap the yellow flower icon **Off**, and optionally turn off **Auto lens switching** in Camera Assistant. Stick to default **12 MP** output (no need for 50 MP or 200 MP mode). |
| **Galaxy S24 / S25 / S26 & Plus** | 50 MP main sensor with a clean `2x` optical-quality crop and fewer close-focus quirks than the Ultra—just apply the One UI toggles above. |
| **Galaxy Z Fold6 / Z Fold7 / Z Fold8** *(incl. Fold8 Ultra)* | Keep the phone **folded** (cover screen facing up) for overhead stands, or **unfolded** for handheld sessions when you want a big viewfinder to check tiny handwriting and borders. On **Z Fold7** and **Z Fold8 Ultra** (both 200 MP main), use the same `2x` + Focus enhancer **Off** habit as the S Ultra; **Z Fold6** and standard **Z Fold8** use 50 MP main sensors. |
| **Galaxy A-Series** *(A35/A36, A55/A56)* | Simpler Camera menus (no Focus enhancer ultrawide jump and usually no Camera Assistant), which makes setup fast. Still switch **Off** *High efficiency pictures*, *Scan documents and text*, *Scene optimizer*, and *Motion photo*—and **skip the dedicated 5 MP Macro mode** under *More* in favor of `1x`/`2x` on the main lens. |
| **Magnetic overhead stands** *(all Galaxy models)* | Even newer "Qi2 Ready" models (S25, S26, Z Fold7, Z Fold8) do **not** have magnets built into the phone body. For a MagSafe/Qi2 magnetic stand, snap on a **Qi2 / MagSafe-compatible magnetic case**—or use a padded spring clamp. |

Use the same gentle [tilt-before-flattening trick](#the-top-down-orientation-trick) from the Pixel section so overhead shots don't randomly rotate.

### Moving Photos from Samsung Galaxy to Mac or Windows
- **Windows PC (USB or Quick Share):** Plug in via USB, switch the phone to **File Transfer**, and copy straight out of `DCIM/Camera/` in File Explorer. Wirelessly, native **Quick Share** works right out of the box (Samsung Quick Share from the Microsoft Store on Galaxy Books, or **Quick Share by Google** on any Windows 10/11 PC).
- **Mac (USB — OpenMTP or `adb pull -a`):** Install **OpenMTP** (free), switch USB mode to **File Transfer**, and copy directly from `DCIM/Camera/` to keep original files and timestamps intact. Power users can also run `adb pull -a /sdcard/DCIM/Camera/`.
- **Mac or Windows (Wi-Fi — LocalSend):** Install **LocalSend** on both devices, open LocalSend on your Galaxy phone, and pick photos directly from `DCIM/Camera/`—skip the Android Share sheet.
- **Quick Share → macOS AirDrop (S24 / S25 / S26 on One UI 8.5+):** Native Quick Share ↔ AirDrop launched on the Galaxy S26 and rolled out via One UI 8.5 updates to the S25 and S24 (`Settings > Connected devices > Quick Share > Share with Apple devices`, with Mac AirDrop set to *"Everyone for 10 minutes"*). Avoid "Share as link" (cloud upload); direct transfers preserve core EXIF capture dates, though macOS file creation timestamps may update to the transfer time. For large boxes or older Galaxy models, **OpenMTP** or **LocalSend** is still the cleanest choice.

---

## Other Android Phones (OnePlus, Motorola, etc.)

The same ground rules apply across OnePlus, Motorola, and other modern Android phones—the main things to watch for are HEIF format, auto-macro lens switching, and aggressive "document scan" pop-ups.

### Camera Settings to Check
- **Save as JPEG (turn HEIF off):**
  - *OnePlus:* `Camera Settings > Format` (or *Capture Format*) → **High Compatibility (JPEG)**.
  - *Motorola & others:* Check Camera Settings for **HEIF / High efficiency** and switch it **Off** so photos save as standard `.jpg`.
- **Turn off auto-tweaks and document pop-ups:** Turn **off** **AI Scene Enhancement**, **Auto Macro** (flower icon), **Motion Photo / Live Photo**, **Flash**, any **Document Scan** suggestions, and color filters.
- **Turn on Grid and Leveler:**
  - *OnePlus:* Turn on **Grid** and **Level** under *Composition assistance* (or *Grid and guides*).
  - *Motorola & others:* Enable **Assistive grid** and **Leveler** in Camera Settings.
- **Use `2x` zoom for index cards, `1x` for full pages,** and avoid `0.5x` ultrawide or low-res dedicated Macro lenses. Use the same gentle [tilt-before-flattening trick](#the-top-down-orientation-trick) so overhead shots don't randomly rotate.

### Transferring to Windows or Mac
- **Windows PC:** Plug in via USB, switch the phone to **File Transfer**, and copy straight out of `DCIM/Camera/` in File Explorer (or use **Quick Share by Google** over Wi-Fi).
- **Mac:** Use **OpenMTP** (USB), **LocalSend** (Wi-Fi—open LocalSend and pick files from `DCIM/Camera/` directly, never from the Android Share sheet), or `adb pull -a`.

---

## iPhone

iPhones take crisp recipe card photos right out of the box, with **one critical setting you must change first**: by default, iPhone shoots HEIC ("High Efficiency") files, which RecipeBoxer cannot read.

### Camera Settings to Change First
1. **Switch to JPEG (`Most Compatible`):** Go to **Settings > Camera > Formats** and select **Most Compatible**. This saves standard `.JPG` files with full timestamps intact.
2. **Turn on Grid and Level:** Go to **Settings > Camera** and switch on both **Grid** and **Level**. When you point the iPhone straight down at a table, Level shows alignment crosshairs so you can hold the phone flat.
3. **Control Auto Macro (Pro models):** Turn on **Settings > Camera > Macro Control**. When you move close to a card, tap the yellow flower icon **off** so the iPhone stays on the sharper main lens instead of switching to the ultrawide.
4. **Turn off Live Photos, Flash, and heavy styles:**
   - Tap the **Live Photos** button (concentric circles) **off** in the Camera app so you don't create companion movie files.
   - Keep **Flash** off, **Photographic Styles** set to **Standard**, and **ProRAW** off.
5. **Save your preferences:** Go to **Settings > Camera > Preserve Settings** and turn on **Live Photo**, **Macro Control**, **Creative Controls**, and **Exposure Adjustment** so your iPhone remembers these choices next time you open the camera.
6. **Lens & zoom:** On 48 MP iPhones (iPhone 14 Pro, 15, 16, and newer), use **`2x`** for index cards and **`1x`** for full cookbook pages; skip `0.5x` ultrawide. Use the slight tilt-before-flattening trick so overhead shots stay upright.

### Moving iPhone Photos to a Mac Without Losing Timestamps
Once you've shot in **Most Compatible (JPEG)** format:
- **USB + macOS Image Capture *(best for big boxes)*:** On your iPhone, go to **Settings > Apps > Photos > Transfer to Mac or PC** *(or **Settings > Photos** on older iOS)* and choose **Keep Originals**. Plug into your Mac, open **Image Capture**, and import directly into a local folder. Every file arrives untouched with full timestamps.
- **AirDrop *(best wireless)*:** Select your photos in the Photos app, tap **Share**, tap **Options** at the top, and toggle **All Photos Data** **on** before sending to your Mac. *(If you kept Live Photos off and didn't edit the shots, you'll get clean original JPEGs; if Live Photos or edits exist, AirDrop may also include companion `.MOV`/`.AAE` files you can ignore.)*
- **Apple Photos on Mac *(if synced via iCloud)*:** Select your cards and choose **File > Export > Export Unmodified Original**. Avoid the regular **File > Export > Export N Photos** option—it re-saves the image and can drop fine-grained timing details.

> [!NOTE]
> **Already shot a batch in HEIC?** Don't reshoot! If the photos are still on your iPhone, temporarily setting *Transfer to Mac or PC* to **Automatic** converts them to JPEG during USB import (usually keeping the capture date). Or transfer the `.HEIC` originals to your Mac and use the short batch-conversion snippet in the [power-user section](#for-power-users-checking-exif-tags--converting-heic) below to convert to high-quality JPEG while keeping exact timestamps.

---

## Flatbed & Sheetfed Scanners

A flatbed or sheetfed (ADF) scanner (Epson, Canon, ScanSnap, Brother, etc.) produces wonderfully flat, glare-free scans—as long as you turn off the "office document cleanup" features that strip out paper clues.

### Recommended Scan Profile
- **Resolution:** **300 DPI** (plenty sharp for small cursive and faint pencil without creating giant files).
- **Color mode:** **24-bit Color (sRGB)**—even for black ink on white index cards. Never scan in Black & White or Grayscale.
- **File format:** **JPEG** (high quality / low compression)—**not PDF**.
- **Turn OFF document cleanup filters:** Switch off **Auto-whitening**, **Remove Background**, **Bleed-through removal**, **Text Enhancement**, and **Auto Color Balance**. Those filters are great for tax forms, but on recipe cards they erase the subtle paper tint, age spots, ruling lines, and faint ink show-through that help RecipeBoxer tell which front belongs to which back.

### Flatbed Tips: Dark Backing & Borders
Most flatbed lids are bright white, which makes cream or yellowed index cards disappear into the background.
- **Add a dark backing:** Tape or place a matte charcoal or dark gray sheet of cardstock or construction paper behind the card (against the underside of the lid).
- **Skip tight auto-crop:** Turn off aggressive auto-crop, or drag a scan box that leaves a small ~5–10% dark border all the way around the card so edges and worn corners stay intact.

### Sheetfed (ADF) Warnings & Card Ordering
- **Protect fragile heirlooms:** Never feed brittle, torn, taped, stapled, clipped, or thick uneven cards through a sheetfed roller—it can jam or tear them. Use a flatbed or your phone for anything delicate.
- **Configure zero-padded sequential filenames:** Most scanners don't write camera timestamps inside JPEG files, so RecipeBoxer falls back to **filename order**. Set your scanner software to number files cleanly like `box1_0001.jpg`, `box1_0002.jpg`, `box1_0003.jpg` in a single folder, and don't rename them out of sequence.
- **Match your scanner's order in RecipeBoxer:**
  - *Duplex (two-sided) sheetfed scanner:* Naturally outputs Card 1 Front, Card 1 Back, Card 2 Front, Card 2 Back. Select **Sequential (Front → Back)** in RecipeBoxer. If you turn on *Auto Blank-Page Removal* for mixed single- and double-sided boxes, spot-check a few cards first to make sure faint pencil notes on a back side aren't mistaken for blank pages and silently dropped.
  - *Simplex sheetfed or flatbed scanner:* Either scan **Front → flip → Back** one card at a time (easiest for mixed boxes), or scan all fronts followed by all backs as a uniform **Split Stack** (all two-sided cards only, keeping exact forward or reversed order to match RecipeBoxer's **Split Stack** / **Split Stack Reversed** setting). Don't mix different ordering styles inside the same folder.

---

## Getting Photos onto Your Computer Without Losing Timestamps

**Best way to load cards into RecipeBoxer: a local folder on your computer.** Pointing RecipeBoxer at a local folder keeps both your original camera timestamps and your exact filename order intact. Browser drag-and-drop uploads and cloud connectors work for quick tests, but they don't preserve folder sort order as reliably when timestamps are missing.

### Quick Comparison: What Works vs. What to Avoid

| Method | Preserves quality & timestamps? | Notes |
| :--- | :---: | :--- |
| **USB to a local folder** *(Image Capture w/ Keep Originals on iPhone; OpenMTP or `adb pull -a` on Mac; File Explorer on Windows)* | **Yes** | Gold standard for large boxes—fast, reliable, zero re-compression. |
| **LocalSend (Wi-Fi)** | **Yes** | Best wireless option for Android and cross-platform. Pick files inside LocalSend from `DCIM/Camera/`—skip the Android Share sheet. |
| **AirDrop (iPhone → Mac)** | **Yes** | Tap **Options > All Photos Data** for guaranteed unmodified originals. |
| **Syncthing-Fork (Wi-Fi)** | **Yes** | Great for automatic ongoing folder sync from Android to Mac/PC. |
| **Apple Photos "Export Unmodified Original"** | **Yes** | Safe if your iPhone photos already synced to your Mac via iCloud. |
| **Google Drive direct upload** *(Drive app `+ > Upload` from camera folder)* | **Mostly** | Best cloud option if you can't use a local folder. Never use the phone's Share sheet to send to Drive. |
| **Google Photos** *(connector, Storage Saver, or Takeout)* | **Avoid** | Google retired its general library-reading API in March 2025, Storage Saver re-compresses photos and can strip timing details, and Takeout splits timestamps into separate `.json` files. |
| **Messaging apps** *(WhatsApp, SMS/MMS, RCS, Telegram)* | **Avoid** | Heavily re-compress photos and strip capture timestamps. |
| **Android Share sheet** *(Gallery/Photos → Share → app)* | **Avoid** | Often hands over a scrubbed copy without full metadata. |
| **Email auto-resize / screenshots / Apple Photos regular Export** | **Avoid** | Shrinks resolution, re-encodes colors, or drops timing metadata. |

---

## For Power Users: Checking EXIF Tags & Converting HEIC

<details>
<summary>Verify your folder's EXIF timestamps and orientation with <code>exiftool</code>, or safely batch-convert accidental HEIC photos on macOS</summary>

### Check EXIF metadata on a folder of photos
Install ExifTool (`brew install exiftool` on macOS) and spot-check a folder before running RecipeBoxer:

```bash
exiftool -a -G1 -s -FileName -FileType -ImageSize -Orientation \
  -DateTimeOriginal -SubSecTimeOriginal -OffsetTimeOriginal -Make -Model -ProfileDescription \
  /path/to/your_recipe_folder/
```

What you want to see:
- `FileType`: `JPEG` (or `PNG` / `WEBP`)
- `DateTimeOriginal` (and ideally `SubSecTimeOriginal` / `OffsetTimeOriginal`): present and matching your capture times
- `Orientation`: consistent across front and back shots (ideally `Horizontal (normal)`)
- `ProfileDescription`: `sRGB` (or blank/default sRGB)

### Safely convert accidental HEIC files to JPEG on macOS
macOS's built-in `sips` converter can drop `SubSecTimeOriginal` and leave mismatched orientation flags if used alone. This loop converts pixels with `sips` at quality 95 and copies the camera timestamp and device tags cleanly with `exiftool` (without copying stale `Orientation` tags onto already-rotated pixels):

```bash
for f in *.heic *.HEIC; do
  [ -e "$f" ] || continue
  out="${f%.*}.jpg"
  sips -s format jpeg -s formatOptions 95 "$f" --out "$out"
  exiftool -q -overwrite_original -TagsFromFile "$f" \
    -DateTimeOriginal -SubSecTimeOriginal -OffsetTimeOriginal -Make -Model "$out"
done
```

</details>

---

Ready to run your folder through RecipeBoxer? Head back to [README.md](README.md) to get started or [docs/USER_GUIDE.md](docs/USER_GUIDE.md) for quality profiles, spend caps, and review shortcuts.
