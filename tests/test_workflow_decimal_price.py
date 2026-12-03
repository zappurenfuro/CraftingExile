"""Regressions for Indonesian decimal entry and mismatched-listing recovery."""
import copy
import threading
import unittest
from unittest.mock import Mock, patch

from craftingexile.workflow_price_input import price_field_text, whole_price_amount
from craftingexile.workflow_live import PriceInput, LiveWorkflow
from contextlib import contextmanager
from craftingexile.merchant_listing import price_spec, verify_price, PriceVerificationError
from test_inventory_listing import state_for_listing
import test_workflow_recovery


class DecimalPriceTests(unittest.TestCase):
    def test_fractional_quotes_round_up_without_lowering_minimums(self):
        from craftingexile.workflow_market import merchant_price_action
        for amount, expected in (('388.2','389'), ('387.2','388'), ('2.5','3'), ('0.001','1'), ('1234.567','1235'), ('40','40')):
            self.assertEqual(whole_price_amount(amount), expected)
        self.assertEqual(merchant_price_action(None, '388.2', '40', 0), '389')
        self.assertEqual(merchant_price_action('389', '388.2', '40', 900), '388')
        self.assertEqual(merchant_price_action(None, '388.2', '400.1', 0), '401')
        self.assertIsNone(merchant_price_action('389', '390.2', '40', 900))
        self.assertIsNone(merchant_price_action('389', '389.2', '40', 900))

    def test_price_input_refuses_all_decimal_and_grouping_marks_before_keys(self):
        from craftingexile.windows import BackendError
        for amount in ('387.2', '387,2', '3,872', '3.872', '0', '-1', '1e3'):
            reader = PriceInput(threading.Event()); reader._key = Mock(); reader.select_all = Mock()
            with self.assertRaises(BackendError): reader.amount(amount)
            reader._key.assert_not_called(); reader.select_all.assert_not_called()

    def test_price_input_sends_only_digits_in_any_locale(self):
        reader = PriceInput(threading.Event())
        for name in ('_check', '_check_modifiers', 'select_all', '_key', '_release_keys'):
            setattr(reader, name, Mock())
        with patch('craftingexile.workflow_live.wait_action'):
            self.assertEqual(reader.amount('388'), '388')
        self.assertEqual([c.args[0] for c in reader._key.call_args_list if c.args[1]], [ord(c) for c in '388'])
        self.assertEqual(reader.allowed_keys, set())

    def test_readback_rejects_tenfold_price_and_retains_requested_price(self):
        s = state_for_listing(); session = s['merchant_listing']
        session.update(phase='price_submit_pending', price=price_spec('387.2', 'chaos'))
        raw = session['raw'].rstrip()+'\n--------\nNote: ~b/o 3872 chaos'
        with self.assertRaisesRegex(PriceVerificationError, 'requested 387.2 chaos.*3872 chaos'):
            verify_price(s, raw, Mock())
        self.assertEqual(session['price']['amount'], '387.2')
        self.assertEqual(session['phase'], 'price_unverified')
        verify_price(s, raw.replace('3872 chaos', '387.2 chaos'), Mock())
        self.assertEqual(session['phase'], 'complete')

    def test_dialog_rounds_pending_decimal_and_verifies_whole_price_before_and_after_submit(self):
        for copied, valid in (('388', True), ('387.2', False), ('387,2', False), ('3872', False)):
            s = state_for_listing(); session = s['merchant_listing']
            session.update(phase='dialog_pending', price=price_spec('387.2', 'chaos'))
            live = LiveWorkflow.__new__(LiveWorkflow); live.state = s
            reader = Mock(); reader.amount.return_value = '388'
            reader.read.side_effect = [copied, session['raw'].rstrip()+'\n--------\nNote: ~b/o 388 chaos']
            @contextmanager
            def scope(*args): yield reader
            live.reader = scope
            live.modal_layout = Mock(return_value=dict(footer=(0,0,1,1), amount=(1,1), outside=(2,2)))
            live.target = Mock(return_value=(3,3)); live.verify_merchant = Mock()
            with patch('craftingexile.workflow_live.ListingChecks'):
                if valid:
                    live.price_dialog(Mock())
                    self.assertEqual(session['phase'], 'complete')
                    self.assertEqual(reader.click_once.call_count, 2)
                else:
                    from craftingexile.windows import BackendError
                    with self.assertRaisesRegex(BackendError, 'whole-number amount'): live.price_dialog(Mock())
                    self.assertEqual(reader.click_once.call_count, 1)  # No submit.


class PriceRecoveryTests(unittest.TestCase):
    def engine(self, phase='dialog_pending', kind='list'):
        return test_workflow_recovery.RecoveryTests().setup_engine(phase, kind)

    def test_bad_submission_stops_without_automatic_recovery_or_second_input(self):
        s, live, market, engine, product = self.engine()
        def fail(*args, **kwargs):
            s['merchant_listing']['phase'] = 'price_unverified'
            raise PriceVerificationError('Price mismatch')
        live.price_dialog.side_effect = fail
        with self.assertRaises(PriceVerificationError): engine.run_job()
        live.price_dialog.assert_called_once()
        live.recover.assert_called_once()  # Initial Resume observation only.
        live.reprice.assert_not_called()
        self.assertFalse(s['workflow']['listings'])
        self.assertIsNotNone(s['workflow']['job'])

    def test_explicit_resume_corrects_new_and_old_mismatch_without_adopting_it(self):
        for age in (0, 901):
            s, live, market, engine, product = self.engine('price_unverified', 'reprice')
            session = s['merchant_listing']
            session['price'] = price_spec('387.2', 'chaos')
            session['observed_price'] = dict(status='Copied price', **price_spec('3872', 'chaos'))
            s['workflow_config']['policies'][product['id']].update(currency='chaos', minimum='40')
            before = copy.deepcopy(s['workflow_config'])
            s['workflow']['listings'] = [dict(status='listed', fingerprint=session['fingerprint'],
                cell=[session['destination']['row'],session['destination']['column']], changed=100-age,
                price=price_spec('3882','chaos'))]
            live.recover.side_effect = lambda *a, **kw: session.update(phase='ready') or 'Same item found'
            def reprice(current, persist):
                self.assertEqual(current['price'], price_spec('388', 'chaos'))
                current['phase'] = 'complete'
            live.reprice.side_effect = reprice
            engine.run_job()
            live.reprice.assert_called_once(); market.search.assert_not_called()
            self.assertEqual(s['workflow']['listings'][0]['price']['amount'], '388')
            self.assertEqual(s['workflow_config'], before)
            self.assertIsNone(s['workflow']['job'])

    def test_changed_minimum_prevents_recovery_from_submitting_an_old_lower_price(self):
        s, live, market, engine, product = self.engine('ready', 'reprice')
        s['merchant_listing']['price'] = price_spec('2.5', 'divine')
        s['merchant_listing']['observed_price'] = dict(status='Copied price', **price_spec('25', 'divine'))
        s['workflow_config']['policies'][product['id']]['minimum'] = '4'
        with self.assertRaisesRegex(RuntimeError, 'below the current minimum'): engine.run_job()
        live.reprice.assert_not_called()

    def test_already_correct_whole_price_is_verified_without_another_submission(self):
        s, live, market, engine, product = self.engine('price_unverified', 'reprice')
        session = s['merchant_listing']; session['price'] = price_spec('387.2', 'chaos')
        s['workflow_config']['policies'][product['id']].update(currency='chaos', minimum='40')
        def recover(*args, **kwargs):
            self.assertEqual(session['price'], price_spec('388', 'chaos'))
            session['phase'] = 'complete'
            return 'Already listed at 388 chaos'
        live.recover.side_effect = recover
        engine.run_job()
        live.reprice.assert_not_called(); live.price_dialog.assert_not_called()
        market.search.assert_not_called()
        self.assertEqual(s['workflow']['listings'][0]['price']['amount'], '388')
        self.assertIsNone(s['workflow']['job'])


if __name__ == '__main__': unittest.main()
