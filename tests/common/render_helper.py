"""Shared helpers for rendered inventory tests."""

import sys

from tests.common import constant as test_constants

if str(test_constants.RENDER_MODULE_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(test_constants.RENDER_MODULE_DIRECTORY))

import render_constants


def index_inventory_devices(inventory):
    """Index a rendered inventory document's devices by name."""
    return {
        device[render_constants.NAME_KEY]: device
        for device in inventory[render_constants.DEVICES_KEY]
    }
