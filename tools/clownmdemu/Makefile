# Builds the headless harness against the ClownMDEmu core cloned in build/clownmdemu/src.
# The core is compiled as one unit (its unity.c); no CMake needed.
ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/../..)
CORE := $(ROOT)/build/clownmdemu/src/common/core
OUT  := $(ROOT)/build/clownmdemu

$(OUT)/clownmdemu-harness: harness.c $(CORE)/unity.c
	cc -O2 -std=c99 -w -I$(CORE)/source -I$(CORE) -I$(CORE)/libraries/clowncommon \
	  -I$(CORE)/libraries/clown68000/source/interpreter -I$(CORE)/libraries/clownz80/source \
	  harness.c $(CORE)/unity.c -o $@
