import logging
import unittest
from unittest.mock import patch

from omegaml import Omega
from omegaml.store.logging import OmegaLoggingHandler, OmegaSimpleLogger
from omegaml.tests.util import OmegaTestMixin


class OmegaLoggingTests(OmegaTestMixin, unittest.TestCase):
    def setUp(self):
        self.om = Omega()
        self.clean()
        self._reset_log()
        self.pylogger = logging.getLogger('root')
        self.previous_loglevel = self.pylogger.getEffectiveLevel()

    def tearDown(self):
        self.pylogger.setLevel(self.previous_loglevel)
        self.assertTrue(all(m.name is not None for m in self.om.datasets.list(raw=True)))

    def _reset_log(self):
        self.om.datasets.drop('.omega/logs', force=True)

    def test_simple_logger(self):
        logger = self.om.logger
        self.assertIsInstance(logger, OmegaSimpleLogger)
        logger.setLevel('DEBUG')
        logger.info('info message')
        logger.error('error message')
        logger.debug('debug message')
        logger.warning('warning message')
        logger.critical('critical message')
        for level in OmegaSimpleLogger.levels:
            expected = 1 if level != 'QUIET' else 0
            df = logger.dataset.get(level=level)
            self.assertTrue(len(df) == expected, f'level {level} did not have a record')
            if expected:
                # msg contains the exact message as passed in
                self.assertEqual(df.iloc[0].msg, f'{level} message'.lower())
                # text contains the formatted msg
                self.assertNotEqual(df.iloc[0].text, f'{level} message'.lower())
                self.assertIn(f'{level} message'.lower(), df.iloc[0].text)

    def test_simple_logger_existing_dataset(self):
        self.om.logger.info('info message')
        # reading an existing log does not write to the store
        om = Omega()
        with patch.object(type(om.datasets), 'put', side_effect=AssertionError('unexpected put')):
            df = om.logger.dataset.get(level='INFO')
        self.assertEqual(list(df['msg']), ['info message'])

    def test_simple_logger_level(self):
        logger = self.om.logger
        self.assertIsInstance(logger, OmegaSimpleLogger)
        logger.setLevel('INFO')
        logger.info('info message')
        logger.debug('error message')
        df = logger.dataset.get(level='DEBUG')
        self.assertTrue(len(df) == 0)
        df = logger.dataset.get(level='INFO')
        self.assertTrue(len(df) == 1)

    def test_simple_logger_quiet(self):
        logger = self.om.logger
        self.assertIsInstance(logger, OmegaSimpleLogger)
        logger.setLevel('INFO')
        logger.info('initialize')  # need this to initialize
        logger.setLevel('QUIET')
        logger.error('info message')
        logger.debug('error message')
        df = logger.dataset.get(level='INFO')
        self.assertTrue(len(df) == 1)
        df = logger.dataset.get(level='DEBUG')
        self.assertTrue(len(df) == 0)
        df = logger.dataset.get(level='ERROR')
        self.assertTrue(len(df) == 0)

    def test_loghandler(self):
        pylogger = self.pylogger
        omlogger = self.om.logger
        handler = OmegaLoggingHandler.setup(logger=pylogger, level='DEBUG', exit_hook=True)
        pylogger.setLevel('DEBUG')
        pylogger.info('info message')
        pylogger.error('error message')
        pylogger.warning('warning message')
        pylogger.debug('debug message')
        df = omlogger.dataset.get()
        self.assertEqual(len(df), 5)  # including init
        pylogger.handlers.remove(handler)
        # msg contains the exact message as passed in
        for level in ['INFO', 'ERROR', 'WARNING', 'DEBUG']:
            df = omlogger.dataset.get(filter=dict(level=level, logger='root'))
            expected = 1
            self.assertEqual(len(df), expected, f'expected 1 message for level {level}')
            if expected:
                self.assertEqual(df.iloc[0].msg, f'{level} message'.lower())
                # text contains the formatted msg
                self.assertNotEqual(df.iloc[0].text, f'{level} message'.lower())
                self.assertIn(f'{level} message'.lower(), df.iloc[0].text)

    def test_named_simplelogger(self):
        """
        test we can get a named logger
        """
        # get a named logger
        logger = self.om.logger.getLogger('foo')
        self.assertIsInstance(logger, OmegaSimpleLogger)
        self.assertNotEqual(logger, self.om.logger)
        self.assertNotEqual(logger.name, self.om.logger.name)
        logger.setLevel('info')
        logger.info('foo')
        df = logger.dataset.get(level='INFO')
        self.assertTrue(len(df) == 1)
        self.assertEqual(df.iloc[0]['logger'], 'foo')
        # change logger name of the default logger
        self.om.logger.setLevel('info')
        self.om.logger.name = 'myname'
        self.om.logger.info('foo')
        df = self.om.logger.dataset.get(filter=dict(level='INFO', logger='myname'))
        self.assertTrue(len(df) == 1)
        self.assertEqual(df.iloc[-1]['logger'], 'myname')

    def test_python_logger_capture(self):
        om = self.om
        # -- get a python logger and add message
        # -- expect message is not in om logger dataset
        logger = logging.getLogger('mytestlogger')
        logger.setLevel('INFO')
        logger.info('foo')
        df = om.logger.dataset.get(level='INFO')
        self.assertTrue(len(df) == 0)
        # -- capture python logger
        # -- expect message is in om logger dataset
        with om.logger.capture(logger):
            logger.info('foo')
        df = om.logger.dataset.get(level='INFO')
        self.assertEqual(len(df), 1)
