from copy import deepcopy

from tests.fixtures_local import CatalogCase
from textile_drop.contracts import Rejected, TextileIntakeReader


class TestContinuation(CatalogCase):

    def rows(self):
        return {row['id']: deepcopy(row) for row in self.sample['initial']['upsert']}

    def publish(self, base, operation_id, **rows):
        upserts = []
        for key, changes in rows.items():
            row = self.rows()[key]
            row.update(changes)
            upserts.append(row)
        return self.portal.station_registry.publish({'base': base, 'operation_id': operation_id, 'upsert': upserts})

    def set_queue(self, base, operation_id, **queues):
        at = self.station_as_of
        changes = {key: {'samples': [{'at': at - 240, 'received_at': at - 238, 'schema': 2, 'value': minutes}]}
                   for key, minutes in queues.items()}
        return self.publish(base, operation_id, **changes)

    def continue_from(self, previous, fraction=None, **options):
        extra = dict(options)
        if fraction is not None:
            extra['continuation'] = {'walked_fraction': fraction}
        return self.perform(request_id='follow-up-' + previous, previous=previous, at=self.station_as_of + 30,
                            options={'continuation': extra.pop('continuation', {})} | extra)

    def test_first_decision_is_still_issued_without_a_previous_receipt(self):
        first = self.perform(request_id='first')
        self.assertEqual(first['state'], 'collection-advised')
        self.assertNotIn('continuation', first)

    def test_other_residents_receipt_is_refused_and_issues_nothing(self):
        self.perform(request_id='resident-a')
        other = TextileIntakeReader('resident-b', ('public',))
        with self.assertRaises(Rejected) as refusal:
            self.portal.search(self.station_request_body(request_id='resident-b-followup', previous='resident-a'),
                               other)
        self.assertEqual((refusal.exception.code, refusal.exception.status), ('receipt-not-yours', 403))
        self.assertNotIn('resident-b-followup', self.read_receipts())

    def test_same_receipt_cannot_produce_two_followups(self):
        first = self.perform(request_id='single-use')
        self.continue_from('single-use')
        with self.assertRaises(Rejected) as refusal:
            self.portal.search(self.station_request_body(request_id='second-followup', previous='single-use',
                                                         at=self.station_as_of + 45), self.reader)
        self.assertEqual(refusal.exception.code, 'receipt-already-continued')

    def test_unknown_previous_is_not_silently_ignored(self):
        with self.assertRaises(Rejected) as refusal:
            self.perform(request_id='orphan', previous='never-issued')
        self.assertEqual(refusal.exception.code, 'receipt-unavailable')

    def test_origin_does_not_accept_newly_requested_category(self):
        self.perform(request_id='letter')
        rows = self.rows()
        rows['east-station-library']['textile_intake_facets'] = ['clothing donation', 'accessible']
        self.publish(1, 'remove-walk-up', **{'east-station-library': rows['east-station-library']})
        followup = self.continue_from('letter', fraction=0.9, donation_drop_need_requires=['walk-up'])
        plan = followup['continuation']
        self.assertEqual(plan['decision'], 'switch-to-alternate')
        self.assertEqual(plan['origin'], 'east-station-library')
        self.assertIn(plan['reason'], ('origin-does-not-accept-amended-request', 'missing-requested-tag'))
        self.assertNotEqual(plan['alternate'], plan['origin'])

    def test_origin_that_still_accepts_keeps_a_resident_who_has_walked_halfway(self):
        self.perform(request_id='halfway')
        followup = self.continue_from('halfway', fraction=0.5)
        plan = followup['continuation']
        self.assertEqual(plan['decision'], 'continue-to-origin')
        self.assertGreater(plan['origin_remaining_minutes'], 0)

    def test_marginal_alternate_gain_is_not_a_reason_to_detour(self):
        # The first receipt sends the resident to the library; afterwards the
        # alternate's forecast improves slightly, but not beyond its own error.
        self.perform(request_id='marginal')
        self.set_queue(1, 'queues', **{'east-station-library': 5, 'station-west': 2})
        followup = self.continue_from('marginal', fraction=0.5)
        plan = followup['continuation']
        self.assertEqual(plan['origin'], 'east-station-library')
        self.assertEqual(plan['decision'], 'continue-to-origin')
        self.assertIn('alternate-gain-within-estimate-error', plan['notes'])
        self.assertEqual(plan['alternate'], 'station-west')

    def test_clearly_earlier_alternate_wins_even_mid_walk(self):
        self.perform(request_id='long-origin')
        self.set_queue(1, 'queues', **{'east-station-library': 20, 'station-west': 2})
        followup = self.continue_from('long-origin', fraction=0.5)
        plan = followup['continuation']
        self.assertEqual(plan['origin'], 'east-station-library')
        self.assertEqual(plan['decision'], 'switch-to-alternate')
        self.assertEqual(plan['alternate'], 'station-west')
        self.assertLess(plan['alternate_remaining_minutes'], plan['origin_remaining_minutes'])

    def test_continuation_points_to_traceable_row_versions(self):
        self.perform(request_id='versioned')
        self.set_queue(1, 'queues', **{'east-station-library': 20, 'station-west': 2})
        followup = self.continue_from('versioned', fraction=0.5)
        plan = followup['continuation']
        self.assertEqual(plan['origin_row_version'], 2)
        self.assertEqual(plan['alternate_row_version'], 2)
        # The prior receipt was issued against release 1 and is traceable.
        self.assertEqual(followup['previous_release'], 1)

    def test_bad_walked_fraction_is_rejected(self):
        with self.assertRaises(Rejected):
            self.continue_from('never', fraction=1.5)

    def read_receipts(self):
        from textile_drop.dropoff_revisions.index_storage import CatalogFile
        with CatalogFile(self.path).locked() as book:
            return book['receipts']


class TestConcurrentContinuation(CatalogCase):

    def test_two_simultaneous_followups_issue_at_most_one(self):
        from concurrent.futures import ThreadPoolExecutor
        self.perform(request_id='shared-receipt')

        def attempt(tag):
            try:
                return ('issued', self.portal.search(
                    self.station_request_body(request_id=tag, previous='shared-receipt',
                                              at=self.station_as_of + 30), self.reader)['receipt'])
            except Rejected as error:
                return ('refused', error.code)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcome = list(pool.map(attempt, ('follow-a', 'follow-b')))
        self.assertEqual([kind for kind, _ in outcome].count('issued'), 1)
        self.assertEqual([value for kind, value in outcome if kind == 'refused'], ['receipt-already-continued'])
