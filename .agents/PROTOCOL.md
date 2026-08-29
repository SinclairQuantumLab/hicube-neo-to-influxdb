# HiCube Neo OPC UA Protocol

## Public specification and product evidence

- OPC 40223 v1.0 was published on 2021-04-19 and owns the namespace
  `http://opcfoundation.org/UA/Pumps/`.
  Source: <https://reference.opcfoundation.org/specs/OPC-40223>
- Its concrete `PumpType` is Pumps namespace numeric NodeId 1052. It requires an
  `Identification` functional group, and every pump must be organized under the
  Machinery `Machines` object.
  Sources: <https://reference.opcfoundation.org/specs/OPC-40223/7.1> and the
  normative OPC Foundation UA-Nodeset repository.
- The Pump Base Server Profile requires more than the Pumps namespace: it also
  requires Embedded UA 2017, Data Access, Complex Types 2017, Aggregate
  Subscription, writable Machinery identification, PumpType mandatory nodes,
  and the Base System conformance unit.
  Source: <https://reference.opcfoundation.org/specs/OPC-40223/9.2.2.2>
- Pfeiffer's public HiCube Neo brochure advertises measurement recording via OPC
  UA but does not declare OPC 40223 conformance.
  Source: <https://www.pfeiffer-vacuum.com/api/empolis/resource/environment/project1_p/documents/pfeifferSharepointProd/48641-brochure-turbo-pumping-station-hicube-neo.pdf>
- The Pfeiffer operating instructions describe an anonymous server at
  `opc.tcp://<ip>:4840` for reading and managing system parameters. Searches of
  that document found no `40223`, `PumpType`, namespace, or Companion
  Specification statement. A mirror of the Pfeiffer customer document is at
  <https://manualzz.com/doc/79721329/pfeiffer-hicube-neo-operating-instruction>.

## 2026-08-27 live evidence

Observed 2026-08-27 from the user's powered and network-reachable HiCube Neo.
All actions were browse/read only.

### Server and transport

- Application: `PVViewer OPC UA Server`; software version `2.136.0`, build 1,
  build date 2023-12-10.
- Application and vendor namespace URI: `urn:pvviewer:NodeOPCUA-Server`.
- The server advertised Anonymous, UserName, and Certificate tokens. It offered
  SecurityPolicy None as well as signed and signed/encrypted endpoints using
  Basic256Sha256, Aes128-Sha256-RsaOaep, and Aes256-Sha256-RsaPss.
- The current probe used Anonymous with SecurityPolicy None because that is the
  documented factory-access path. Production deployment should prefer a secure
  endpoint if the device certificate lifecycle can be managed.

### Information model

- `NamespaceArray` contained exactly the standard UA namespace and
  `urn:pvviewer:NodeOPCUA-Server`.
- The OPC 40223 Pumps, Machinery, and DI namespaces were absent.
- `ServerProfileArray` did not declare a Pumps profile.
- A complete traversal of `Types` browsed 2,442 nodes and found zero nodes in the
  PVViewer namespace. The five PVViewer root objects use standard
  `BaseObjectType`; their parameter variables use standard
  `BaseDataVariableType`. There is no vendor `PumpingStationType` or `PumpType`.
- The `Objects` traversal captured 994 nodes without truncation: 63 Objects, 865
  Variables, and 66 Methods. PVViewer groups are `SYS`, `P1`, `P1C1`, `P2`, and
  `G1`.
- This is a vendor-specific parameter model and is not an OPC 40223
  implementation. The namespace absence alone is decisive; the missing standard
  type and instance organization independently confirm the result.

### Identified components and useful current-state nodes

- `P1` is the HiPace turbo-pump channel and reports its integrated electronic
  drive `TC 80`. Candidate telemetry includes parameter
  303 error code, 309 actual speed, 310 drive current, 313 drive voltage, 316
  drive power, 330 pump-bottom temperature, 311 operating hours, and 319 pump
  cycles.
- `P2` reports the separate `MVP030` pump. It exposes the analogous 303, 309,
  310, 313, 316, 330, and 311 parameters.
- `G1` reports `PKR 2x1 (CC)` and exposes `G1_pressure` with a valid OPC UA
  `EUInformation` value of `mbar`.
- `P1C1` currently exposes only parameter 728, fan-on temperature.
- Every directly inspected parameter variable reported Anonymous `CurrentRead`
  and `CurrentWrite`, including status and actual-value nodes. No write was
  attempted. Treat the server as a control surface, not merely a telemetry
  endpoint.

### Metadata and timestamp behavior

- `P1_309_ActualSpd`, `P2_309_ActualSpd`, and `G1_pressure` report a 1000 ms
  minimum sampling interval and `Historizing=false`.
- `G1_pressure` supplies engineering units correctly. The inspected P1/P2
  numeric unit children returned null ExtensionObjects, so those units must be
  verified against Pfeiffer parameter documentation rather than inferred only
  from values.
- Live `SourceTimestamp` values are UTC and change with source values. The OPC UA
  server clock was 14.149 seconds behind the collector clock during one check.
  This is clock skew, not apparent transport lag.
- A wide snapshot contains fields with different SourceTimestamps. The relay's
  timestamp policy therefore remains an explicit schema decision.

## Hypotheses not yet promoted to facts

- The PVViewer namespace may be shared with other Pfeiffer products, but only
  this HiCube Neo tree has been observed. Do not advertise support for all
  PVViewer or Pfeiffer devices from this evidence.

## Implemented runtime contract (2026-08-28)

The implementation uses a simple single-device snapshot relay. Runtime resolves
`urn:pvviewer:NodeOPCUA-Server` on every connection, constructs exact string
NodeIds, and reads the following Values in one Read service with
`TimestampsToReturn=Both`:

| Normalized attribute | Exact string identifier |
| --- | --- |
| `serial_number` | `P1_355_Serial No` |
| `p1_error_code` | `P1_303_Error code` |
| `p1_actual_speed_hz` | `P1_309_ActualSpd` |
| `p1_drive_current_a` | `P1_310_DrvCurrent` |
| `p1_pump_operating_hours_h` | `P1_311_OpHrsPump` |
| `p1_drive_voltage_v` | `P1_313_DrvVoltage` |
| `p1_drive_power_w` | `P1_316_DrvPower` |
| `p1_pump_cycles` | `P1_319_PumpCycles` |
| `p1_pump_bottom_temperature_deg_c` | `P1_330_TempPmpBot` |
| `p2_error_code` | `P2_303_Error code` |
| `p2_actual_speed_hz` | `P2_309_ActualSpd` |
| `p2_drive_current_a` | `P2_310_DrvCurrent` |
| `p2_pump_operating_hours_h` | `P2_311_OpHrsPump` |
| `p2_drive_voltage_v` | `P2_313_DrvVoltage` |
| `p2_drive_power_w` | `P2_316_DrvPower` |
| `p2_pump_temperature_deg_c` | `P2_330_TempPump` |
| `g1_pressure_mbar` | `G1_pressure` |

The P1 serial number, P1/P2 actual speed, and G1 pressure are core required
Values. Other mapped Values may be omitted only when the server reports
`BadNodeIdUnknown` or a Good DataValue contains no value; other non-Good quality
fails the snapshot. Numeric physical quantities normalize to finite floats.
Pump cycles normalize to an integer, accepting the integral floating-point
representation observed live.

The observed server exposes no confirmed HiCube station-level serial-number
node. Pfeiffer's TC 80 operating instructions define parameter 355 as the TC 80
electronic drive unit's serial number; the HiPace 80 Neo instructions identify
TC 80 as the turbo pump's integrated electronic drive and distinguish the drive
and turbo-pump rating plates. `P1_355_Serial No` is therefore the P1/TC 80 drive
serial, not a station serial or turbo-pump-body serial. It remains the stable
station identity tag for schema compatibility and is read automatically rather
than duplicated in deployment settings.

Primary documentation:

- Pfeiffer Vacuum, *TC 80 Electronic drive unit operating instructions*,
  parameter set entry 355 (`Serial No`):
  <https://www.pfeiffer-vacuum.com/api/empolis/resource/environment/project1_p/documents/pfeifferSharepointProd/62245-PT0659BEN_D.pdf>
- Pfeiffer Vacuum, *HiPace 80 Neo with TC 80 operating instructions*, product
  identification and rating-plate locations:
  <https://www.pfeiffer-vacuum.com/global/assets/130721/1/Instruction%20Manual%20HiPace%2080%20Neo%20with%20TC%2080_EN_en.pdf>

One batch becomes one station-wide InfluxDB point using a collector UTC
timestamp taken after the Read. This is intentional because individual Values
have mixed SourceTimestamps and unchanged Values may retain old timestamps.
The source/server timestamps remain available to the quality boundary but are
not misrepresented as one station timestamp.

PVViewer supplies `G1_pressure` in mbar, so the normalized source attribute
remains `g1_pressure_mbar`. At the InfluxDB boundary, `main.py` converts the
value with `1 mbar = 760 / 1013.25 Torr` and writes the exact field name
`G1 Pressure[Torr]`.

The uncharacterized `P1_STATUS` and `P2_STATUS` Values and the writable
P1C1 fan-on configuration are not part of the schema. Runtime does not use
Methods, writes, fuzzy browsing, hard-coded namespace indexes, or asyncua's
automatic reconnection.

The current runtime uses `asyncua.sync.Client`. The
wrapper's `SyncNode.read_params()` call preserves the same explicit
`ReadParameters`, one-service batch, DataValue quality, and timestamp request as
the asynchronous baseline; no application coroutine or event loop remains.
Network discovery uses bounded worker threads around this same synchronous
client and retains network-address result order.

After a failed source operation, runtime closes the existing session and makes
one immediate reconnect/read attempt. The deployer-controlled `timeout_s`
limits connection and OPC UA operations; there is no additional reconnect
delay.

`settings.host` accepts a hostname, IPv4 literal, or bare IPv6 literal without a
scheme or embedded port. The separate optional integer `settings.port` defaults
to 4840. The trusted local host and the source-validated port are passed
separately to the source client, which brackets IPv6 only when it constructs the
OPC UA endpoint.

## Network discovery contract

`query_device.py` takes an explicit IPv4 or IPv6 CIDR and checks its hosts with
bounded concurrency. It probes port 4840 by default; `--port` selects a
nondefault port. Hosts with a closed selected port are omitted. For each
open-port candidate, the client establishes an OPC UA session on that same
port, resolves `urn:pvviewer:NodeOPCUA-Server`, and reads only
`P1_355_Serial No`. A candidate is verified only when those checks succeed.

Discovery is limited to 4,096 addresses. It does not browse the full address
space, read telemetry, write Values, or call Methods.

## Historical CSV import contract

`upload_csv.py` accepts one or more UaExpert exports of the PVViewer G1 Value
with the exact columns
`PrimaryKey`, `DataType`, `Value`, `StatusCode`, `SourceTimeStamp`, and
`ServerTimeStamp`. The opaque export `PrimaryKey` is not used for identity or
schema. Each row must report OPC UA Float datatype `0x000a`, Good status
severity, finite nonnegative pressure, and timezone-aware source and server
timestamps. Good status values with information bits remain valid. Duplicate
source instants across the selected files are rejected because they would
target the same InfluxDB series point.

The user-confirmed meaning of CSV `Value` is G1 pressure in hPa. Since hPa and
mbar are numerically equal, the importer applies the live relay's exact
`760 / 1013.25` conversion and writes a float under `G1 Pressure[Torr]`. Every
row becomes a sparse point in measurement `pfeiffer_hicube_neo` with the
separately supplied P1/TC 80 `Serial number` tag. No missing P1 or P2 field is
invented.

The importer uses aware `SourceTimeStamp` normalized to UTC for historical
placement; `ServerTimeStamp` is validated but is not the point time. This
import-only timestamp policy deliberately differs from the live station-wide
collector timestamp. It preserves the archived observation time without
changing `main.py`'s live acquisition policy.

All CSV rows are validated and accumulated into one records dictionary array
before credentials are opened. Dry-run does not open the auth file or construct
an InfluxDB client. An authorized upload writes synchronous batches of 100
records by default; `--batch-size` selects another positive bound. The terminal
progress bar advances after each successful batch and reports `i/N` without a
percentage. `--at-once` instead submits the complete array in one request and
shows no progress bar.

No failed or interrupted request is retried automatically. In batch mode,
earlier requests may already be stored when a later request fails. The importer
reports the confirmed completed-record count and distinguishes a currently
failed or interrupted request whose outcome may be ambiguous.
