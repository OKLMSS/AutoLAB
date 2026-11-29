"""Move 100 uL from one well to another with the complex command transfer()."""

from opentrons import protocol_api

metadata = {"apiLevel": "2.20"}

def run(protocol: protocol_api.ProtocolContext):
    plate = protocol.load_labware(
        load_name="corning_96_wellplate_360ul_flat",
        location=1)
    tiprack_1 = protocol.load_labware(
            load_name="opentrons_96_tiprack_300ul",
            location=2)
    p300 = protocol.load_instrument(
        instrument_name="p300_single_gen2",
        mount="left",
        tip_racks=[tiprack_1])
    # transfer 100 µL from well A1 to well B1
    p300.transfer(100, plate["A1"], plate["B1"])
