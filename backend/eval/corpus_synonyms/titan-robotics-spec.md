# Titan Arm — Robotics Platform Specification

> Authoritative platform spec for the high-payload assembly manipulator. Defines product identity,
> motion control, engineering ownership, and the safety envelope. This spec governs any change that
> reaches a production cell.

## Product identity

The Titan Arm is a six-axis industrial manipulator built for high-payload assembly. The Titan Arm
provides six degrees of freedom and a rated payload of 25 kilograms at full extension, with
sub-millimeter repeatability across the working envelope.

## Motion control — the Bedrock controller

Real-time motion is governed by the Bedrock controller, a dedicated hardware unit running a 1 kHz
closed-loop servo cycle. The Bedrock controller executes trajectory planning on-board and fails safe to
a torque-off state if the control loop misses two consecutive cycles.

## Engineering ownership

Sana Okoro is the lead robotics engineer for the platform. Sana Okoro owns the safety-certification
package and must approve any change to the servo firmware before it reaches a production cell.

## Safety envelope

The arm executes a Category-0 stop when a light curtain is broken. Firmware builds are staged to a
single test cell and must pass a 24-hour soak before any fleet-wide rollout, because an unvetted servo
build can defeat the fail-safe timing.
