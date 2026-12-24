"""A made-up house to run everything against: no hardware, no network, no real data.

The tools do not know they are in a demo. Only the edges are replaced: ssh
answers come from `world`, the switches are real telnet servers on localhost,
and the UPS is a real (fake) upsd. The tests use the same pieces.
"""
