package io.globex.commerce.persistence;

import com.baomidou.mybatisplus.annotation.*;

@TableName("sku_inventory")
public class Sku {
    @TableId(type=IdType.INPUT) public String skuId;
    public String productId;
    public String merchantId;
    public String title;
    public Long priceMinor;
    public String currency;
    public Integer stock;
    public Long version;
    @TableField(exist=false) public String amountScope="merchandise_only";
}
