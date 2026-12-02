"""Keep bytecode caches out of the sealed macOS app resources."""
import sys

sys.dont_write_bytecode = True
