# Harangue enclosure

Both versions fit around a Raspberry Pi 5 with its existing rubber base, an Adafruit 1.14-inch Mini PiTFT and a USB microphone. Dimensions are in millimetres. The two versions have different mating surfaces. Use the tray and lid from the same row.

| Version | Outside dimensions | OpenSCAD | Parts for one enclosure |
| --- | --- | --- | --- |
| V1 · First print | 98.6 × 69.6 × 30.0 | [Two-piece source](v1/harangue_shell.scad) | [Tray](v1/tray.stl) and [lid](v1/lid.stl), one each |
| V2 · Slide locks | 98.6 × 77.0 × 31.6 | [Slide-lock source](harangue_lock_v2.scad) | One [tray](stl/tray.stl), one [lid](stl/lid.stl) and two [keys](stl/key.stl) |

## V1 · First print

![The original tray with the lid raised and seated](../images/enclosure-v1.png)

This is the version I sent to the lab printer. The open floor leaves a 5 mm ledge for the base. The lid has a 2 mm skirt. The 26 mm inside height runs from the ledge to the underside of the lid. The microphone projects beyond the case.

Print the tray ledge down and the lid flat face down, both at 100% scale. The original slicing setup used PLA, a 0.4 mm nozzle, 0.20 mm layers, two walls, 15% infill and no supports. With power off, seat the rubber base, then lower the lid. Check that the display is clear, both buttons spring back and the microphone and power plug have room. The lid lifts off for access.

To regenerate the first two parts from this folder, select `tray` or `lid` in OpenSCAD, or use the commands below.

```sh
openscad -o v1-tray.stl -D 'part="tray"' v1/harangue_shell.scad
openscad -o v1-lid.stl -D 'part="lid"' v1/harangue_shell.scad
```

## V2 · Slide locks

The design fits around the existing rubber base. It leaves the screen, two buttons, microphone and cable accessible. Its nominal outside dimensions are 98.6 × 77.0 × 31.6 mm before the microphone and cable. The internal height allowance is 26 mm.

![Two rails and their removable keys](../images/enclosure.png)

### Print and fit

1. Print the [tray coupon](stl/coupon_tray.stl), [lid coupon](stl/coupon_lid.stl) and one [standard key](stl/key.stl) first. Align the coupons as they would meet on the assembled case. Slide the key to the stop by hand. Nominal clearance is 0.30 mm. The [looser key](stl/key_loose.stl) has a 0.50 mm allowance for diagnosing a tight fit.
2. Print one [tray](stl/tray.stl), one [lid](stl/lid.stl) and two standard keys. Use the supplied orientation at 100% scale. The trial slicing settings were PLA, a 0.4 mm nozzle, 0.20 mm layers and three walls. The lid lies outside face down. Keep the locking grooves free of material.
3. With power disconnected, unplug the microphone and cable. Rest the rubber base on the tray ledge. Align the window and buttons, then lower the lid. The stops should bear on the rubber edge. Check that the lid clears the display, board and header before fitting either key.
4. Slide both keys from the microSD end toward the USB end. Check button travel, plug clearance and an unobstructed microphone opening. Remove the keys before lifting the lid.
5. Check for movement on the desk, reconnect the microphone and run a short supervised capture test. Inspect the temperature and check for throttling. Keep the unit on the desk until the separate laptop attachment and retention have been tested.

### Edit the parts

The [OpenSCAD file](harangue_lock_v2.scad) defines the printable solids. For example, run this from the hardware folder.

```sh
openscad -o v2-tray.stl -D 'part="tray"' harangue_lock_v2.scad
openscad -o v2-lid.stl -D 'part="lid"' harangue_lock_v2.scad
openscad -o v2-key.stl -D 'part="key"' harangue_lock_v2.scad
```

Use `assembled` for an assembly preview or `layout` to view the parts together. The other part names are `key_loose`, `coupon_tray` and `coupon_lid`. Adjust the key geometry and reprint a coupon before changing the scale of the case. Slice the STL files for the printer in use. This archive contains no machine-specific toolpaths.

[Back to the project](../README.md)
