"""Explicit attribute definitions and parsing rules for ingestion pipeline 2."""
from dataclasses import asdict, dataclass
import re
import unicodedata

VERSION = "2.1.0"
DEFAULT_CATEGORY = "edge ai systems"
MANUFACTURERS = ("Seeed Studio", "AI Blox", "NVIDIA", "Neousys", "Aetina", "Vecow")
SPEC_ORDER = ("Identity", "Compatibility", "Compute", "Performance", "Memory", "Storage",
              "Power", "I/O", "Connectivity", "Thermal", "Mechanical", "Compliance",
              "Ecosystem", "Environmental", "Software", "Application")


def key(text):
    return "".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text or "").casefold()))


def slug(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


@dataclass(frozen=True)
class Attribute:
    spec_type: str
    name: str
    kind: str
    description: str
    unit: str = ""

    @property
    def id(self):
        return slug(self.spec_type) + "." + slug(self.name)

    def export(self):
        return {"attribute_id": self.id, **asdict(self), "rule_id": "parse." + self.kind + ".v1"}


ATTRIBUTES = []


def add(spec, entries):
    for entry in entries:
        name, kind, description, *unit = entry
        ATTRIBUTES.append(Attribute(spec, name, kind, description, unit[0] if unit else ""))


add("Compatibility", [
    ("Compute Platforms", "label", "Compute platform explicitly listed as compatible."),
    ("Compute Module Families", "label", "Compatible compute-module family name, kept intact."),
])
add("Compute", [
    ("CPU Cores", "count", "Reported CPU core count."),
    ("GPU Architecture", "label", "Reported GPU architecture name."),
    ("GPU CUDA Cores", "count", "Reported CUDA core count."),
    ("Tensor Cores", "count", "Reported Tensor core count; an explicit zero is retained."),
    ("NVDLA Engines", "count", "Reported NVDLA engine count; an explicit zero is retained."),
])
add("Performance", [
    ("Max AI Performance (TOPS)", "quantity", "Reported maximum TOPS, separate from Super mode and its precision/basis qualifiers.", "TOPS"),
    ("Max AI Performance, Super mode (TOPS)", "quantity", "Reported maximum TOPS specifically in Super mode.", "TOPS"),
    ("Max FP32 TFLOPS", "quantity", "Reported maximum FP32 throughput.", "TFLOPS"),
])
add("Memory", [
    ("Memory", "quantity", "Reported memory capacity; not inferred from the model name.", "GB"),
    ("Memory Type", "identifier", "Memory technology identifier, including its generation suffix."),
    ("Memory Bandwidth (GB/s)", "quantity", "Reported memory bandwidth outside the separately labeled Super mode field.", "GB/s"),
])
add("Storage", [("Onboard Storage", "quantity", "Reported onboard storage capacity.", "GB")])
add("Power", [
    ("Power Envelope", "range", "Reported lower and upper power-envelope endpoints.", "W"),
    ("Power Input", "range", "Reported input-voltage range.", "V"),
])
add("I/O", [
    ("PoE", "boolean", "Explicit value for the combined PoE capability field."),
    ("CAN Bus", "boolean", "Explicit CAN-bus support value."),
    ("CAN Port Count", "count", "Reported number of CAN ports."),
    ("Ethernet Ports", "count", "Reported number of Ethernet ports."),
    ("Max Ethernet Speed", "quantity", "Reported maximum Ethernet speed; no port-count inference.", "GbE"),
    ("USB Ports", "count", "Reported number of USB ports."),
    ("M.2 Slot", "boolean", "Explicit M.2-slot support value, separate from count and key/size."),
    ("SIM Slot", "boolean", "Explicit SIM-slot support value."),
])
add("Connectivity", [("Cellular", "identifier", "Cellular technology label, such as 4G/LTE, preserved intact.")])
add("Thermal", [
    ("Min Operating Temp (device)", "quantity", "Reported minimum device operating temperature.", "°C"),
    ("Max Operating Temp (device)", "quantity", "Reported maximum device operating temperature.", "°C"),
    ("Module Max TTP Temperature", "quantity", "Reported module TTP temperature limit, separate from junction temperature.", "°C"),
    ("Module Max Junction Temperature", "quantity", "Reported module junction temperature limit.", "°C"),
])
add("Mechanical", [
    ("Form Factor", "form_factor", "Connector pin count/type and ordered two-dimensional footprint."),
    ("Dimensions", "dimensions", "Three physical dimensions in source order; axes are not guessed.", "mm"),
    ("Weight", "quantity", "Reported device mass.", "g"),
    ("Shock Rating", "shock", "Full shock-test statement, with explicitly recognized measurement and standard components."),
    ("Vibration Rating", "vibration", "Full vibration-test statement, preserving standard, method and test conditions."),
])
add("Compliance", [("Certifications", "certifications", "List of certification/compliance labels exactly claimed in the source.")])
add("Ecosystem", [("Partner Programs", "label", "Named partner program; not evidence of product manufacturer.")])

add("Compatibility", [("Compute Modules", "label", "Compatible module model name, including capacity suffix, kept intact.")])
add("Performance", [
    ("AI Performance Basis", "performance_basis", "Precision, throughput metric, sparsity and explicitly stated operating mode."),
    ("Max FP32 TFLOPS, Super mode", "quantity", "Reported maximum FP32 throughput specifically in Super mode.", "TFLOPS"),
    ("Max FP4 AI Performance (TFLOPS)", "quantity", "Reported FP4 throughput; never substituted for INT8 TOPS or FP32 throughput.", "TFLOPS"),
])
add("Memory", [("Memory Bandwidth, Super mode (GB/s)", "quantity", "Reported bandwidth specifically in Super mode.", "GB/s")])
add("Power", [
    ("Power Envelope, Super mode", "range", "Reported power-envelope range specifically in Super mode.", "W"),
    ("Max Power Consumption", "quantity", "Explicit maximum power-consumption value.", "W"),
    ("PoE Standard", "identifier", "PoE standard identifier, preserved as text."),
    ("PoE Total Power Budget (W)", "quantity", "Reported total PoE power budget; not a per-port budget.", "W"),
])
add("I/O", [
    ("PoE Port Count", "count", "Reported number of PoE ports."),
    ("Digital IO", "boolean", "Explicit combined digital-I/O support value."),
    ("Digital I/O Channels (Total)", "count", "Reported total digital-I/O channel count; not derived by summing other rows."),
    ("Digital Input Channels", "count", "Reported digital-input channel count."),
    ("Digital Output Channels", "count", "Reported digital-output channel count."),
    ("Serial COM", "boolean", "Explicit serial-COM support value."),
    ("Serial Port Count", "count", "Reported serial-port count."),
    ("HDMI", "boolean", "Explicit HDMI support value."),
    ("DisplayPort", "boolean", "Explicit DisplayPort support value."),
    ("MIPI Camera Inputs", "count", "Reported MIPI camera-input count."),
    ("GMSL Camera Inputs", "count", "Reported GMSL camera-input count."),
    ("SFP/QSFP Ports", "count", "Reported combined SFP/QSFP port count; no split by connector is inferred."),
    ("PCIe Max Generation", "count", "Reported maximum PCIe generation number."),
    ("M.2 Slot Count", "count", "Reported M.2-slot count, independent of a key/size list."),
    ("M.2 Slots (Key / Size)", "slots", "List of M.2 keys paired with explicit four-digit size codes."),
    ("mPCIe", "boolean", "Explicit Mini-PCIe support value."),
    ("Mini-PCIe Slot Count", "count", "Reported Mini-PCIe-slot count."),
    ("SD/TF Card", "boolean", "Explicit combined SD/TF-card support value."),
])
add("Storage", [('2.5" Drive Bays', "count", "Reported number of 2.5-inch drive bays; the label's 2.5 is not the value.")])
add("Connectivity", [("WiFi/Bluetooth", "boolean", "Explicit combined wireless support value; individual versions are not inferred.")])
add("Thermal", [
    ("Cooling", "cooling", "Cooling label or explicitly listed alternatives, without choosing an installed option."),
    ("Operating Temp Condition", "conditions", "Conditions qualifying device operation, preserved as complete phrases."),
])
add("Mechanical", [
    ("IP Rating", "identifier", "Ingress-protection identifier, kept as text."),
    ("Mounting Type", "mounting", "Explicit list of mounting options, retaining multiword names."),
])
add("Ecosystem", [("Marketplace Listings", "label", "Named marketplace listing/program label.")])
add("Environmental", [("Humidity Rating", "humidity", "Humidity value/range and its explicit temperature and non-condensing conditions.")])
add("Software", [("SDK Support", "identifier", "SDK name and version retained as one identifier.")])
add("Application", [("Application Domains", "label", "Application domain explicitly listed by the source.")])

ATTRIBUTES.sort(key=lambda a: SPEC_ORDER.index(a.spec_type))
LOOKUP = {(key(a.spec_type), key(a.name)): a for a in ATTRIBUTES}
# Every alias is explicit and attribute-specific. No fuzzy/transitive matching.
ALIASES = {}  # Add reviewed (normalized_spec, normalized_attribute) -> canonical pairs here.
IDENTITY = {key(n): n for n in ("Manufacturer", "Product Line", "Lifecycle Status", "Device Type")}
