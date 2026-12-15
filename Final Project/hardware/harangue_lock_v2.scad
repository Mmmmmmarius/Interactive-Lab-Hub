/*
  Harangue enclosure: removable slide locks, rubber-only restraint.
  Coordinates and access cutouts originate in the previous Harangue shell.
  Lengths are millimetres. This is a fit prototype, not a certified enclosure.
  Run: openscad -o tray.stl -D 'part="tray"' harangue_lock_v2.scad
*/
part="layout";  // tray, lid, key, key_loose, coupon_tray, coupon_lid, layout, assembled
$fn=40;
eps=.04;
board_x=85; board_y=56;
bumper_x=89.6; bumper_y=60.6;
gap=.60; wall=2; floor_t=2; ledge=5;
inner_x=bumper_x+2*gap; inner_y=bumper_y+2*gap;
outer_x=inner_x+2*wall; outer_y=inner_y+2*wall;
tray_h=floor_t+26; lid_t=2; lip=2; rim=1.6; fit=.30;
b=rim+fit; lx=outer_x+2*b; ly=outer_y+2*b;
ox=wall+gap+(bumper_x-board_x)/2;
oy=wall+gap+(bumper_y-board_y)/2;
usb_y0=-1; usb_y1=57; power_x0=3; power_x1=49; sd_y0=8; sd_y1=43;
screen_x0=-2; screen_x1=40.5; screen_y0=29.5; screen_y1=54;
button_y0=32; button_y1=50.5; button_drop=12; mic_x0=82; mic_y0=34;

// Standard and fallback C-key profiles differ only in mating clearance.
key_fit=.30; key_fit_loose=.50; key_l=14.4;
rail_l=14; rail_x=[66,18]; detent_x=11.65; detent_z=-1.17;
bottom_prof=[[-.75,-5],[.8,-5],[3.8,-2],[3.8,-.45],[-.75,-.45]];
top_prof=[[1.35,.1],[3.8,.1],[3.8,.9],[2.7,2],[1.35,2]];
male_env=[[-2,-5],[.8,-5],[3.8,-2],[3.8,.9],[2.7,2],[-2,2]];
key_outer=[[.85,-6.35],[2.05,-6.35],[5.58,-2.82],[5.58,2.55],[4.50,3.63],[2.29,3.63],[2.29,1.62],[.85,-4.32]];
// Bumper only: adjust after a no-power fit. No lip touches PCB or connectors.
bumper_rib=.43;
hold_gap=10.50;                  // floor/support ledge to hold-down finger
hold_reach=1.30;                 // into cavity from wall, leaving 1.60 mm to PCB
// Rear feet at x>=14 mm, front foot away from power/HDMI plugs.
hold_front=[66]; hold_rear=[14,61];

module rounded_box(x,y,z,r=3){
  hull() for(px=[r,x-r],py=[r,y-r]) translate([px,py]) cylinder(r=r,h=z);
}
// Extrude a Y(outward)/Z profile in case X; profiles rise without supports in the saved orientations.
module x_profile(profile, length){
  multmatrix([[0,0,1,0],[1,0,0,0],[0,1,0,0],[0,0,0,1]])
    linear_extrude(height=length) polygon(profile);
}
module rail_location(idx){
  translate([rail_x[idx],idx==0?0:outer_y,tray_h])
    if(idx==0) mirror([0,1,0]) children();
    else children();
}
module lower_rail(){
  x_profile(bottom_prof,rail_l);
  // Rounded bump has about 0.20 mm interference with the standard key.
  translate([detent_x,3.79,detent_z]) sphere(r=.52,$fn=24);
  // End stop, with supporting 45-degree ramp; mesh joins the lower rail.
  translate([rail_l-.15,0,0])
    x_profile([[-.75,-6.04],[.8,-6.04],[5.50,-1.34],[5.50,-.55],[-.75,-.55]],2);
}
module upper_rail(){
  x_profile(top_prof,rail_l);
}
module rib_y(x,back=false){
  translate([x,back?outer_y-wall:wall,floor_t-eps])
    if(back) mirror([0,1,0]) rib_profile();
    else rib_profile();
}
module rib_profile(){
  hull() {
    translate([0,-eps]) cube([6,bumper_rib+eps,1.5]);
    translate([.55,-eps,2.1]) cube([4.9,eps*2,.12]);
  }
}
module rib_x(y,right=false){
  translate([right?outer_x-wall:wall,y,floor_t-eps])
    if(right) rotate([0,0,90]) rib_profile(); else mirror([1,0,0]) rotate([0,0,90]) rib_profile();
}
module tray_shell(){
  difference(){
    rounded_box(outer_x,outer_y,tray_h);
    translate([wall,wall,floor_t]) cube([inner_x,inner_y,tray_h]);
    translate([wall+ledge,wall+ledge,-1]) rounded_box(inner_x-2*ledge,inner_y-2*ledge,floor_t+2);
    translate([outer_x-wall-1,oy+usb_y0,floor_t]) cube([wall+2,usb_y1-usb_y0,tray_h]);
    translate([ox+power_x0,-1,floor_t]) cube([power_x1-power_x0,wall+2,tray_h]);
    translate([-1,oy+sd_y0,floor_t]) cube([wall+2,sd_y1-sd_y0,tray_h]);
    translate([-1,oy+button_y0,tray_h-button_drop]) cube([wall+2,button_y1-button_y0,button_drop+1]);
    translate([ox+mic_x0,oy+mic_y0,floor_t]) cube([outer_x,outer_y,tray_h]);
  }
}
module tray(){
  union(){
    tray_shell();
    for(idx=[0,1]) rail_location(idx) lower_rail();
    for(x=[60,75]) rib_y(x);
    for(x=[13,57,72]) rib_y(x,true);
    // Low end stops under port openings; they stand only 2.2 mm above the ledge.
    for(y=[8,25]) rib_x(y);
    for(y=[8,25]) rib_x(y,true);
  }
}
module cap_shell(){
  // Install-space model, same screwless slip-skirt and control windows as the first print.
  difference() {
    translate([-b,-b,tray_h-lip]) rounded_box(lx,ly,lid_t+lip,4);
    translate([-fit,-fit,tray_h-lip-eps]) rounded_box(outer_x+2*fit,outer_y+2*fit,lip+2*eps,3.3);
    // Remove the skirt locally where it would occupy the tray's lower lock rail.
    for(idx=[0,1]) rail_location(idx) translate([-.45,-.55,-lip-.11]) cube([rail_l+2.8,b+.69,lip+.23]);
    translate([ox+screen_x0,oy+screen_y0,tray_h-1]) cube([screen_x1-screen_x0,screen_y1-screen_y0,lid_t+2]);
    translate([-b-1,oy+button_y0,tray_h-lip-1]) cube([b+ox+screen_x0+2,button_y1-button_y0,lid_t+lip+2]);
    translate([ox+mic_x0,oy+mic_y0,tray_h-lip-1]) cube([lx,ly,lid_t+lip+2]);
    for(i=[0:5]) translate([ox+22+i*5,oy+5,tray_h-1]) cube([2,18,lid_t+2]);
    translate([outer_x-wall-1,oy+usb_y0,tray_h-lip-1]) cube([b+wall+2,usb_y1-usb_y0,lip+1+.16]);
  }
}
module finger(x,back=false){
  // Standing from the printed lid face upward. Only the slim silicone toe enters the old cavity.
  toe=floor_t+hold_gap;
  translate([x,back?outer_y:0,0])
    if(back) mirror([0,1,0]) finger_profile(toe);
    else finger_profile(toe);
}
module finger_profile(toe){
  // The vertical sides sit inside the tray inner face. A 45-degree gusset meets the cap.
  // Start > wall and end < oy, so it cannot reach nominal PCB.
  x_profile([[2.24,toe+.45],[2.67,toe],[wall+hold_reach,toe],
             [wall+hold_reach,tray_h+.20],[2.24,tray_h+.20]],7);
}
module cap(){
  union(){
    cap_shell();
    for(idx=[0,1]) rail_location(idx) upper_rail();
    for(x=hold_front) finger(x);
    for(x=hold_rear) finger(x,true);
  }
}
module lid_print(){
  translate([b,outer_y+b,tray_h+lid_t]) rotate([180,0,0]) cap();
}
module key_profile(c){
  difference(){
    polygon(key_outer);
    offset(r=c,$fn=18) polygon(male_env);
  }
}
module key_print(c=key_fit){
  // Single thick wall: print the C-section flat; lock loads then run in-layer.
  translate([-.85,6.35,0]) difference(){
    linear_extrude(height=key_l) key_profile(c);
    translate([3.79,detent_z,detent_x-(rail_l-.15-key_l)]) sphere(r=.65,$fn=24);
    // Small dot identifies the loose coupon key on its top axial face.
    if(c>key_fit+.05) translate([5.05,0,key_l-.45]) cylinder(h=.6,r=.34,$fn=22);
  }
}

module lock_coupon_tray(){
  // Exactly the front rail + end stop intersected at the real seam height.
  translate([-rail_x[0]+4,6,tray_h*-1+7])
    intersection(){tray(); translate([rail_x[0]-4,-6,tray_h-7]) cube([22,13,7]);}
}
module lock_coupon_lid(){
  // Preserve lid's face-down print pose and original seam fit.
  translate([-rail_x[0]+4-b,8-(outer_y+b),0])
    intersection(){lid_print();translate([rail_x[0]-4+b,outer_y+b-6,0]) cube([22,12,4.1]);}
}
if(part=="tray") tray();
if(part=="lid") lid_print();
if(part=="key") key_print();
if(part=="key_loose") key_print(key_fit_loose);
if(part=="coupon_tray") lock_coupon_tray();
if(part=="coupon_lid") lock_coupon_lid();
if(part=="assembled"){
  tray(); cap();
  for(idx=[0,1]) rail_location(idx) translate([rail_l-.15-key_l,0,0])
    multmatrix([[0,0,1,0],[1,0,0,0],[0,1,0,0],[0,0,0,1]])
      translate([.85,-6.35,0]) key_print();
}
if(part=="layout"){
  tray(); translate([0,outer_y+17,0]) lid_print();
  for(i=[0:1]) translate([i*12,2*outer_y+30,0]) key_print();
}




module k_c(idx, c=key_fit, ax=0){
 rail_location(idx) translate([rail_l-.15-key_l+ax,0,0])
    multmatrix([[0,0,1,0],[1,0,0,0],[0,1,0,0],[0,0,0,1]]) translate([.85,-6.35,0]) key_print(c);
}
module check_volume(){ translate([-100,-100,-100]) cube(1); children(); }
if(part=="collide_cap_tray") check_volume() intersection(){cap();tray();}
if(part=="collide_key_tray") check_volume() intersection(){k_c(0);tray();}
if(part=="collide_key_cap") check_volume() intersection(){k_c(0);cap();}
if(part=="collide_key2_tray") check_volume() intersection(){k_c(1);tray();}




