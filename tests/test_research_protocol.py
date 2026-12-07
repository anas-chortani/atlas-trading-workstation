"""Compatibility and probability-gate integration, isolated from market services."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from trading_agent.research_ml import analyze
from test_research_ml import candles


class ProtocolIntegrationTests(unittest.TestCase):
    def test_authoritative_gate_cannot_be_bypassed_by_reference_model(self):
        bars = candles()
        protocol = {'gate': {'passed_historical_gate': False},
                    'prediction': {'probability_up': None, 'withheld_reason': 'No unseen evidence.'}}
        with patch('trading_agent.research_validation.evaluate_validation', return_value=protocol):
            result = analyze(bars, source='live', now=bars[-1].timestamp+900)
        self.assertEqual(result['validation_v2'], protocol)
        self.assertEqual(result['validation_status'], 'baseline_not_beaten')
        self.assertIsNone(result['prediction']['probability_up'])
        self.assertIn('No unseen evidence', result['prediction']['withheld_reason'])
        self.assertEqual(len(result['validation']['folds']), 3)
        self.assertIn('reference', result['validation']['role'])

    def test_drift_and_source_guards_survive_a_successful_historical_gate(self):
        bars = candles()
        protocol = {'gate': {'passed_historical_gate': True},
                    'prediction': {'probability_up': None, 'withheld_reason': 'Feature drift.'}}
        with patch('trading_agent.research_validation.evaluate_validation', return_value=protocol):
            result = analyze(bars, source='live', now=bars[-1].timestamp+900)
        self.assertIsNone(result['prediction']['probability_up'])
        self.assertIn('drift', result['prediction']['withheld_reason'])
        protocol['prediction'] = {'probability_up': .6, 'withheld_reason': ''}
        with patch('trading_agent.research_validation.evaluate_validation', return_value=protocol):
            practice = analyze(bars, source='Practice', now=bars[-1].timestamp+900)
            stale = analyze(bars, source='live', now=bars[-1].timestamp+4000)
        self.assertIsNone(practice['prediction']['probability_up'])
        self.assertIsNone(stale['prediction']['probability_up'])


if __name__ == '__main__':
    unittest.main()
