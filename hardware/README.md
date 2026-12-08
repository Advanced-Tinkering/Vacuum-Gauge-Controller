# Hardware - Vacuum Gauge Controller

Hardware revision **V2.2**, developed by **Advanced Tinkering**. This directory contains the editable PCB project, schematic exports, bills of materials and enclosure model for the controller. Hardware revisions are tracked independently of software releases. The V2.84 software was developed for the V2.2 controller hardware.

## Design files

| File | Description |
| --- | --- |
| [EasyEDA Pro project](EasyEDA/ProPrj_RaspberryPi_Gauge_Controller_V2.2_2026-11-23.epro2) | Native editable project containing the controller and Raspberry Pi adapter PCB designs and schematics. |
| [Main controller schematic (PDF)](Schematics/Gauge_Controller_V2.2_Schematic_2026-11-23.pdf) | Main controller board schematic. |
| [Raspberry Pi adapter schematic (PDF)](Schematics/Gauge_Controller_V2.2_Schematic_RaspberryPi_2026-11-23.pdf) | Raspberry Pi adapter board schematic. |
| [Main controller BOM (XLSX)](BOM/Gauge_Controller_V2.2_BOM_2026-11-23.xlsx) | Component list for the main controller board. |
| [Raspberry Pi adapter BOM (XLSX)](BOM/RPI_Adapter_Board_BOM_2026-12-04.xlsx) | Component list for the Raspberry Pi adapter board. |
| [Enclosure model (STEP)](Enclosure/Gauge_Controller_Case.step) | Mechanical model for CAD import and enclosure fabrication planning. |

## Opening the PCB project

Use [EasyEDA Pro](https://pro.easyeda.com/). Import or open the local `.epro2` project archive using the editor's local project import/open function. Keep the archive intact; it is not an EasyEDA Standard JSON file. The editor version recorded in the archive is `3.2.149.88089769`. Verify that both schematic and PCB designs open correctly before making changes.

Separate Gerber, drill and pick-and-place exports are not included in this hardware package. Generate the required fabrication and assembly outputs from the appropriate PCB in EasyEDA Pro, and review them against the matching schematic and BOM before ordering. The enclosure STEP file is a geometry exchange file, not the original parametric CAD project.

## Documentation and integration

- [Hardware Connector Guide V2.2 (PDF)](../docs/Hardware_Connector_Guide_V2.2_Final.pdf): connectors, interfaces and wiring.
- [Software Installation Guide V2.84 (PDF)](../docs/Software_Installation_Guide_V2.84_Final.pdf): Raspberry Pi setup and software installation.
- [Project overview](../README.md)

Before powering a newly assembled board, independently check the design, component ratings, footprints, wiring, power supplies and instrument compatibility. The provided files do not constitute a safety certification or guarantee of measurement accuracy.

## Contributing

Hardware improvements, corrections and documentation updates are welcome. Please describe the affected board and revision, the reason for each change, any software compatibility implications, and the verification performed. If a design changes, update its schematic exports and BOM together and identify changes to the hardware revision as appropriate. See the [contribution guidelines](../CONTRIBUTING.md).

## License

The original project materials in this directory are covered by the [Advanced Tinkering Vacuum Gauge Controller Source-Available License v1.0](../LICENSE.txt), to the extent of the rights held by Advanced Tinkering. Third-party components, libraries and other separately licensed material remain subject to their own terms.

Personal, educational, research and internal professional use, modification, free sharing under the license conditions, and commissioned fabrication for the user's own use are permitted. Commercial resale of covered controllers, kits, PCB assemblies or software requires prior written permission. See the full license for the precise terms.
