// Harangue shell, bumper fit prototype. All dimensions are in millimetres.
//
// The lower ring supports the existing rubber base around its perimeter.
// The upper part leaves the display, A/B buttons and microphone exposed.
//
// Nominal footprints come from the Pi 5 and Raspberry Pi Bumper drawings
// and Adafruit's 1.14-inch Mini PiTFT board layout. See README.md.
// Check the marked access points with the actual hardware during the first fit.
//
// Render one part at a time for printing:  part = "tray";  or  part = "lid";

part = "both";           // "tray", "lid" or "both" (lid shown beside the tray)

// ---- Raspberry Pi 5 board (official mechanical drawing) ----
board_x = 85;            // long side
board_y = 56;            // short side
hole_inset = 3.5;        // mounting holes from the SD-card end and from both long edges
hole_span_x = 58;        // 3.5 -> 61.5
hole_span_y = 49;        // 3.5 -> 52.5

// ---- clearances ----
bumper_x = 89.6;         // MEASURE: official bumper's nominal outside footprint
bumper_y = 60.6;
gap = 0.6;               // space between the rubber base and the wall on each side
wall = 2.0;
floor_t = 2.0;
ledge = 5;               // the rubber base rests on this perimeter ledge
stack_h = 25;            // nominal stack allowance used to size the cavity
headroom = 1;            // together these give the 26 mm inside height confirmed on 16 Nov 2026
lid_t = 2.0;
lip = 2.0;               // how far the lid's rim drops over the tray
rim = 1.6;               // thickness of the lid's skirt
fit = 0.3;               // clearance between skirt and tray on each side

// ---- openings in the tray walls ----
// Open to the top so that protruding plugs can enter with the rubber base.
// Coordinates are relative to the Pi board. USB-A is on the right in top view.
usb_y0 = -1;  usb_y1 = 57;     // MEASURE: include the external microphone body
power_x0 = 3;  power_x1 = 49;  // USB-C and both micro-HDMI sockets
sd_y0 = 8;  sd_y1 = 43;       // card slot and power button

// ---- window in the lid for the Mini PiTFT ----
// Adafruit 1.14-inch PCB on pins 1-24. The two switch centres are only
// 3.56 mm from the board's left edge. MEASURE: check finger access on both.
screen_x0 = -2;  screen_x1 = 40.5;
screen_y0 = 29.5; screen_y1 = 54;
button_y0 = 32;  button_y1 = 50.5; // finger entry from the left between the two switches
button_drop = 12;                  // lower the wall below the left-hand finger entry
mic_x0 = 82;  mic_y0 = 34;         // open corner around the mic on the upper USB-A port

// ---- cooling ----
vent_count = 6;          // slots in the lid over the processor
vent_x0 = 22;  vent_y0 = 5;  vent_len = 18;  vent_w = 2;  vent_pitch = 5;

// ---- derived ----
inner_x = bumper_x + 2 * gap;
inner_y = bumper_y + 2 * gap;
outer_x = inner_x + 2 * wall;
outer_y = inner_y + 2 * wall;
tray_h = floor_t + stack_h + headroom;
ox = wall + gap + (bumper_x - board_x) / 2;
oy = wall + gap + (bumper_y - board_y) / 2;
$fn = 40;

module rounded_box(x, y, z, r = 3) {
    hull() for (px = [r, x - r], py = [r, y - r])
        translate([px, py, 0]) cylinder(r = r, h = z);
}

module tray() {
    difference() {
        rounded_box(outer_x, outer_y, tray_h);
        // Cavity for the rubber base; leave its underside open to air.
        translate([wall, wall, floor_t]) cube([inner_x, inner_y, tray_h]);
        translate([wall + ledge, wall + ledge, -1])
            rounded_box(inner_x - 2 * ledge, inner_y - 2 * ledge, floor_t + 2);
        translate([outer_x - wall - 1, oy + usb_y0, floor_t])
            cube([wall + 2, usb_y1 - usb_y0, tray_h]);
        translate([ox + power_x0, -1, floor_t])
            cube([power_x1 - power_x0, wall + 2, tray_h]);
        translate([-1, oy + sd_y0, floor_t])
            cube([wall + 2, sd_y1 - sd_y0, tray_h]);
        translate([-1, oy + button_y0, tray_h - button_drop])
            cube([wall + 2, button_y1 - button_y0, button_drop + 1]);
        translate([ox + mic_x0, oy + mic_y0, floor_t])
            cube([outer_x, outer_y, tray_h]);
    }
}

module lid() {
    lx = outer_x + 2 * (rim + fit);
    ly = outer_y + 2 * (rim + fit);
    // The cutouts below use the installed top view. Reverse Y for face-down
    // printing. Turning the lid over its long axis then restores that view,
    // with the USB-A relief still at the same X end of the tray.
    translate([0, ly, 0]) mirror([0, 1, 0])
    difference() {
        rounded_box(lx, ly, lid_t + lip, r = 4);
        // pocket that takes the top of the tray
        translate([rim, rim, lid_t]) rounded_box(outer_x + 2 * fit, outer_y + 2 * fit, lip + 1, r = 3.3);
        // screen window
        translate([rim + fit + ox + screen_x0, rim + fit + oy + screen_y0, -1])
            cube([screen_x1 - screen_x0, screen_y1 - screen_y0, lid_t + 2]);
        // Join the window to the left edge so a fingertip can reach both switches.
        translate([-1, rim + fit + oy + button_y0, -1])
            cube([rim + fit + ox + screen_x0 + 2, button_y1 - button_y0, lid_t + lip + 2]);
        // Clear the black microphone head and its grille at the upper USB-A corner.
        translate([rim + fit + ox + mic_x0, rim + fit + oy + mic_y0, -1])
            cube([lx, ly, lid_t + lip + 2]);
        // vents over the processor
        for (i = [0 : vent_count - 1])
            translate([rim + fit + ox + vent_x0 + i * vent_pitch, rim + fit + oy + vent_y0, -1])
                cube([vent_w, vent_len, lid_t + 2]);
        // keep the USB end open so the lid does not block the plugs
        translate([lx - rim - fit - wall - 1, rim + fit + oy + usb_y0, lid_t])
            cube([rim + fit + wall + 2, usb_y1 - usb_y0, lip + 1]);
    }
}

if (part == "tray") tray();
if (part == "lid") lid();                // printed as modelled: outside face on the bed
if (part == "both") {
    tray();
    translate([0, outer_y + 12, 0]) lid();
}
