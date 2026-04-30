import os
import csv
import unittest
from unittest.mock import patch, magic_mock
import sys

# Add the project root to sys.path
sys.path.append(r'c:\Users\nagra\Desktop\Fleet\final_fm\FM_latest')

from services.path_planner_service import _get_device_current_location

class TestLocationResolution(unittest.TestCase):
    def setUp(self):
        self.device_id = "test_rob"
        self.devices_csv = r'c:\Users\nagra\Desktop\Fleet\final_fm\FM_latest\data\devices.csv'
        self.log_csv = os.path.join(r'c:\Users\nagra\Desktop\Fleet\final_fm\FM_latest\data\device_logs', f"{self.device_id}.csv")

    @patch('services.path_planner_service.os.path.exists')
    @patch('services.path_planner_service._read_latest_device_state')
    @patch('builtins.open')
    def test_priority_devices_csv(self, mock_open, mock_read_log, mock_exists):
        # Setup: devices.csv exists and has zone '10'
        # Log has zone '99' (stale)
        mock_exists.side_effect = lambda p: p == self.devices_csv or p == self.log_csv
        
        # Mock csv.DictReader for devices.csv
        mock_file = magic_mock()
        mock_open.return_value.__enter__.return_value = mock_file
        
        # We need to mock the iterator of DictReader
        # Since _get_device_current_location calls csv.DictReader(f)
        with patch('csv.DictReader') as mock_dict_reader:
            mock_dict_reader.return_value = [
                {'device_id': 'other', 'current_location': '5'},
                {'device_id': self.device_id, 'current_location': '10'}
            ]
            
            mock_read_log.return_value = {'current_location': '99'}
            
            loc = _get_device_current_location(self.device_id)
            
            self.assertEqual(loc, '10', "Should prioritize devices.csv over log")

    @patch('services.path_planner_service.os.path.exists')
    @patch('services.path_planner_service._read_latest_device_state')
    def test_fallback_to_log(self, mock_read_log, mock_exists):
        # Setup: devices.csv doesn't exist or doesn't have the device
        mock_exists.return_value = False
        mock_read_log.return_value = {'current_location': '99'}
        
        loc = _get_device_current_location(self.device_id)
        self.assertEqual(loc, '99', "Should fall back to log if devices.csv is missing")

if __name__ == '__main__':
    unittest.main()
