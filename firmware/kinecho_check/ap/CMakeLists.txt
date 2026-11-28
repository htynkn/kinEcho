set(incs .)
set(srcs
    ap_main.c
    ke_led.c
    ke_keys.c
    ke_audio.c
    ke_net.c
    ke_api.c
    ke_wifi_shim.c
)

# bk_wifi / bk_netif / lwip_intf_v2_1：Wi-Fi STA + BSD socket
# WS2812B 走 SPI0_MOSI（P16），SPI 驱动在默认构建里，CONFIG_SPI=y 即可
set(priv_req  media_service multimedia bk_network_provisioning
             bk_wifi bk_netif lwip_intf_v2_1)

armino_component_register(SRCS "${srcs}" INCLUDE_DIRS "${incs}" PRIV_REQUIRES "${priv_req}")
