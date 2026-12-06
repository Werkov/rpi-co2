This is a setup from Raspberry Pi Zero 2 W and Home Assistant for collection of
data from SCD41 CO2 sensor.

## Flashing

```
# download image from 
# https://build.opensuse.org/projects/home:mkoutny:branches:openSUSE:Factory:ARM/packages/kiwi-templates-Minimal:RaspberryPi/repositories/images/binaries

blkdiscard -f /dev/mmcblk0
dd if=openSUSE-Tumbleweed-Minimal-Image.aarch64-1.0.0-RaspberryPi-Build62.1.raw of=/dev/mmcblk0 status=progress conv=spars
```

(The discard+sparse should make flashing quicker by skipping zeroes.)

Configure what is needed in `<EFI-mount>/combustion/config.env`.

Plug-in the SD card and wait until RPi boots and connects to configured wi-fi.

## Home Assistant

Edit `/opt/ha/configuration.yaml`, minimally add the snippet from
`scd41/command-integration.yaml`.

TODO figure out HA data preservation between image flashing.

## Benchmarking

```
cd bench
set ID (date +%s) ; echo $ID ;  ./abench.sh -t 60 -c 4 -e data/$ID.csv | tee data/$ID.out
```

Possibly edit `bench/datasets.yaml` and run `aggregate-ab.py && plot-ab.py` for
visualizations.
