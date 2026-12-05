set(incs .)
set(srcs
    ap_main.c
    ke_config.c
    ke_cli.c
    ke_setup.c
    ke_web.c
    ke_led.c
    ke_keys.c
    ke_audio.c
    ke_voice.c
    ke_voice_data.c
    ke_net.c
    ke_tls.c
    ke_ca.c
    ke_api.c
    ke_wifi_shim.c
)

# bk_wifi / bk_netif / lwip_intf_v2_1：Wi-Fi STA + BSD socket
# WS2812B 走 SPI0_MOSI（P16），SPI 驱动在默认构建里，CONFIG_SPI=y 即可
# easy_flash / bk_cli：配置区（easyflash）+ 串口配网命令
set(priv_req  media_service multimedia bk_network_provisioning
             bk_wifi bk_netif lwip_intf_v2_1 easy_flash bk_cli psa_mbedtls)

armino_component_register(SRCS "${srcs}" INCLUDE_DIRS "${incs}" PRIV_REQUIRES "${priv_req}")
