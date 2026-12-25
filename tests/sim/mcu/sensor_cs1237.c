// Simulated leveling sensor: replaces src/sensor_cs1237.c.
//
// Accepts the commands of the original and never triggers. In the K3M config
// the trigger reaches the main MCU over a wire (PB15), which SIM_AXES models.
//
// This file may be distributed under the terms of the GNU GPLv3 license.

#include "basecmd.h" // oid_alloc
#include "command.h" // DECL_COMMAND

struct cs1237 { uint8_t enabled; };

void
command_config_cs1237(uint32_t *args)
{
    oid_alloc(args[0], command_config_cs1237, sizeof(struct cs1237));
}
DECL_COMMAND(command_config_cs1237, "config_cs1237 oid=%c level_pin=%u"
             " dout_pin=%u sclk_pin=%u register=%u sensitivity=%i");

void
command_enable_cs1237(uint32_t *args)
{
    struct cs1237 *cs = oid_lookup(args[0], command_config_cs1237);
    cs->enabled = args[1];
}
DECL_COMMAND(command_enable_cs1237, "enable_cs1237 oid=%c state=%c");

void
command_checkself_cs1237(uint32_t *args)
{
    sendf("cs1237_checkself_flag oid=%c flag=%c", args[0], 1);
}
DECL_COMMAND(command_checkself_cs1237, "checkself_cs1237 oid=%c write=%c");

void
command_reset_cs1237(uint32_t *args)
{
}
DECL_COMMAND(command_reset_cs1237, "reset_cs1237 oid=%c count=%c");

void
command_query_cs1237_diff(uint32_t *args)
{
    sendf("cs1237_diff oid=%c diff=%i raw=%i", args[0], 0, 0);
}
DECL_COMMAND(command_query_cs1237_diff, "query_cs1237_diff oid=%c");

void
command_start_cs1237_report(uint32_t *args)
{
    sendf("cs1237_state oid=%c adc=%i raw=%i state=%c", args[0], 0, 0, 0);
}
DECL_COMMAND(command_start_cs1237_report, "start_cs1237_report oid=%c"
             " enable=%c ticks=%i print_state=%c sensitivity=%i");
