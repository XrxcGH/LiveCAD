# bd_warehouse

Standard parts, millimeters. They count as bought. Cut their holes with `bore` and `tapped` of `machining`.

- `bd_warehouse.fastener`, all with `(size, length, fastener_type)`:
  - `SocketHeadCapScrew`: "asme_b18.3" #0-80 to 1-14; "iso4762" M1.6-0.35 to M64-6
  - `ButtonHeadScrew`: "iso7380_1" M3-0.5 to M16-2
  - `CounterSunkScrew`: "iso10642" M3-0.5 to M24-3; "iso14581" M2-0.4 to M10-1.5; "iso14582" M3-0.5 to M10-1.5; "iso2009" M1-0.25 to M20-2.5; "iso7046" M1.6-0.35 to M10-1.5
  - `HexHeadScrew`: "din931" M1.6-0.35 to M36-4; "iso4014" M1.6-0.35 to M64-6; "iso4017" M1.6-0.35 to M64-6
  - `PanHeadScrew`: "asme_b_18.6.3" #3-48 to 3/8-16; "iso14583" M2-0.4 to M10-1.5; "iso1580" M1.6-0.35 to M10-1.5
  - `SetScrew`: "iso4026" M1.4-0.3 to M24-3
  - `ShoulderScrew`: "iso7379" M5-0.8 to M20-2.5
- `bd_warehouse.fastener`, all with `(size, fastener_type)`:
  - `HexNut`: "iso4032" M1.6-0.35 to M64-6; "iso4033" M5-0.8 to M36-4; "iso4035" M1.6-0.35 to M52-5
  - `HexNutWithFlange`: "din1665" M5-0.8 to M20-1.5
  - `SquareNut`: "din557" M5-0.8 to M16-2
  - `HeatSetNut`: "AE-SamZhihui" M1.4-0.3-H1.5-D2.3 to M6-1-H11-D8; "CNCKitchen" M2-0.4-3 to M4-0.7-4; "Hilitchi" M2-0.4-6 to M6-1-12; "McMaster-Carr" M2-0.4-Short to M5-0.8-Standard; "ruthex" M2-0.4-4 to M6-1-6.8
  - `PlainWasher`: "iso7089" M1.6 to M36; "iso7091" M1.6 to M64; "iso7093" M2.5 to M36; "iso7094" M5 to M36
  - `ChamferedWasher`: "iso7090" M5 to M160
- `bd_warehouse.bearing`, all with `(size)`:
  - `SingleRowDeepGrooveBallBearing`: M3-10-4 M4-9-2.5 M4-11-4 M4-12-4 M4-13-5 M4-16-5 M5-11-3 M5-13-4 M5-16-5 M5-19-6 M6-13-3.5 M6-15-5 M6-19-6 M7-14-3.5 M7-17-5 M7-19-6 M7-22-7 M8-16-4 M8-19-6 M8-22-7 M8-24-8 M9-17-4 M9-20-6 M9-24-7 M9-26-8 M10-19-5 M10-22-6 M10-26-8 M10-28-8 M10-30-9 M10-35-11
  - `SingleRowAngularContactBallBearing`: M10-30-9 M12-32-10 M12-37-12 M15-35-11 M15-42-13 M17-40-12 M17-47-14 M20-52-15 M25-62-17
- `bd_warehouse.shaft_key`: `ShaftKey(shaft_diameter, length)`, `Keyway(key, keyway_type="shaft" or "hub", fit="Loose", "Sliding", or "Tight")`.
- `bd_warehouse.retaining_ring`: `ExternalSnapRing("10")` for a 10 mm shaft and `InternalSnapRing("26")` for a 26 mm bore, `RetainingRingGroove(ring)`. A ring is drawn as it is before it is fitted.
- `bd_warehouse.sprocket`: `Sprocket(num_teeth, chain_pitch=12.7, roller_diameter=7.9375, thickness=2.1336, bore_diameter=0)`.
- `bd_warehouse.open_builds`: rails, plates, motors, and whole actuators such as `CBeamAssembly`, which are bought in one piece. A part of your own among the children of one needs a `process`, or it counts as bought with it and is not checked.
