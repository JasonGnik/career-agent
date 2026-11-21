"""Synthetic contrasts for the quantity gate, independent of either model."""
import pytest

from career_agent.quantities import quantities, unsupported_quantities


TRUTHFUL = [
    ('Reviewed 37 overnight sensor alerts.', 'Reviewed 37 sensor alerts from the overnight shift.'),
    ('Counted 19 ceramic tiles at the depot.', 'Counted 19 depot tiles.'),
    ('Audited 23 warehouse invoices flagged for tax.', 'Audited 23 flagged tax invoices.'),
    ('Recorded 51 bird calls during the spring survey.', 'Logged 51 spring survey calls.'),
    ('Updated four diagrams for the cooling system.', 'Updated 4 cooling-system diagrams.'),
    ('Inspected seven of the replacement filters.', 'Inspected 7 replacement filters.'),
    ('Assembled 18 cable harnesses for prototypes.', 'Assembled 18 prototype harnesses.'),
    ('Resolved eleven customer support tickets.', 'Closed 11 tickets for customer support.'),
    ('Proofread six captions for the gallery walls.', 'Proofread six gallery wall captions.'),
    ('Compiled a report spanning 2 pages.', 'Compiled a 2-page report.'),
    ('Worked with 13 field technicians.', 'Collaborated with 13 techs in the field.'),
    ('Filed 33 requests for maintenance.', 'Filed 33 maintenance work requests.'),
    ('I led 15 workshops for apprentices.', 'I led 15 apprentice training sessions.'),
    ('Ran 18 acceptance test cases.', 'Ran 18 acceptance tests.'),
    ('Ran 28 quality assurance checks on lamps.', 'Ran 28 lamp QA checks.'),
    ('Logged 16 errors during integration testing.', 'Logged 16 integration-test defects.'),
    ('Wrote 5 guides for new hires and revised 2 welcome letters.',
     'Wrote 5 onboarding guides and revised 2 letters welcoming new hires.'),
    ('During one month I tested 17 backup relays.', 'I tested 17 backup relays in one month.'),
    ('I saved a recording lasting 20 seconds.', 'I saved a 20-second audio recording.'),
    ('Prepared 3 packs of replacement labels.', 'Prepared three packs of labels.'),
    ('Reviewed 8 weekly reports per branch office.', 'Reviewed 8 reports per office.'),
    ('At my May 2029 fellowship graduation I thanked 4 graduates.',
     'As a 2029 fellowship graduate, I thanked four graduates.'),
    ('In 2028 I graduated with a geology degree.', 'As a 2028 geology graduate, I hold a geology degree.'),
    ('Served on the steering committee from 2021–2023.', 'My steering committee service ended in 2023.'),
    ('The exhibition opened in May 2027.', 'The May 2027 exhibition opened.'),
    ('Began the design fellowship on 2024-09-18.', 'My design fellowship began on September 18, 2024.'),
]

UNIT_SWAPS = [
    ('Inspected 7 pairs of boots.', 'Inspected 7 boots.'),
    ('Inspected 7 pairs of boots.', 'Inspected 7 sets of boots.'),
    ('Moved 4 dozen boxes.', 'Moved 4 boxes.'),
    ('Checked four dozen hinges.', 'Checked 4 hinges.'),
    ('Stored 8 sets of keys.', 'Stored 8 keys.'),
    ('Received 16 packs of labels.', 'Received 16 labels.'),
    ('Purchased a 4-pack refill.', 'Purchased 4 refills.'),
    ('Counted 22 boxes of screws.', 'Counted 22 screws.'),
    ('Moved 5 cases of jars.', 'Moved 5 jars.'),
    ('Tested 13 batches of paint.', 'Tested 13 cans of paint.'),
    ('Stored 4 bundles of cables.', 'Stored 4.'),
    ('Scanned 15 tags per pallet.', 'Scanned 15 tags.'),
    ('Logged 6 incidents per site.', 'Logged 6 incidents per shift.'),
    ('Found 4 errors per 100 readings.', 'Found 4 errors per 100 devices.'),
    ('Reduced wait time by 12 percent.', 'Reduced wait time by 12 minutes.'),
    ('An audit took 8 minutes.', 'An audit took 8 hours.'),
    ('Sent 12 notices and received 4 replies.', 'Received 12 replies.'),
    ('Counted 2000 labels and 5 markers.', 'Counted 2000 markers.'),
    ('Measured 9 storage bins and 5 metal shelves.', 'Measured 9 metal shelves.'),
]


@pytest.mark.parametrize('fact,claim', TRUTHFUL)
def test_truthful_quantity_reaches_semantic_review(fact, claim):
    assert not unsupported_quantities(quantities(claim), [dict(quote=fact, value=fact)])


@pytest.mark.parametrize('fact,claim', UNIT_SWAPS)
def test_explicit_unit_swap_is_withheld(fact, claim):
    assert unsupported_quantities(quantities(claim), [dict(quote=fact, value=fact)])
