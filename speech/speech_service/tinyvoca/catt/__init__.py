# Vendored from CATT (github.com/abjadai/catt) via oddadmix/tiny-voca-arabic-v2, Apache-2.0; see LICENSE.

"""
CATT: Character-based Arabic Tashkeel Transformer package.
"""

from .models import CATTEncoderDecoder, CATTEncoderOnly
from .utils import remove_non_arabic

__version__ = "1.0.2"
__author__ = "Faris Alasmary"
__email__ = "farisalasmary@gmail.com"
