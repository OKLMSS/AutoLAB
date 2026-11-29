"""Loop over reservoir wells and distribute 20 uL from each one to a whole row of a 96-well plate with distribute()."""

from opentrons import protocol_api

metadata = {"apiLevel": "2.20"}

def run(protocol: protocol_api.ProtocolContext):
    plate = protocol.load_labware(
        load_name="corning_96_wellplate_360ul_flat",
        location=1)
    tiprack_1 = protocol.load_labware(
        load_name="opentrons_96_tiprack_300ul",
        location=2)
    reservoir = protocol.load_labware(
        load_name="usascientific_12_reservoir_22ml",
        location=4)
    p300 = protocol.load_instrument(
        instrument_name="p300_single_gen2",
        mount="left",
        tip_racks=[tiprack_1])

    # distribute 20 µL from reservoir:A1 -> plate:row:1
    # distribute 20 µL from reservoir:A2 -> plate:row:2
    # etc...
    # range() starts at 0 and stops before 8, creating a range of 0-7
    for i in range(8):
        p300.distribute(20, reservoir.wells()[i], plate.rows()[i])
