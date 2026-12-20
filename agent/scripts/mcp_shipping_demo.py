"""仅用于 MCP 联通演示，金额是模拟值，不可用于真实报价。"""
import argparse
from mcp.server.fastmcp import FastMCP

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18080)
    args = parser.parse_args()
    server = FastMCP("shipping-demo", host="127.0.0.1", port=args.port,
                     stateless_http=True, json_response=True)

    @server.tool()
    def quote_shipping(destination: str, weight_kg: float) -> dict:
        """模拟运费查询。destination 为目的地，weight_kg 必须大于0，不代表真实承运商报价。"""
        if not destination.strip() or weight_kg <= 0 or weight_kg > 1000:
            raise ValueError("请提供目的地和0至1000公斤之间的重量")
        return {"destination": destination, "weight_kg": weight_kg,
                "shipping_fee": round(10 + weight_kg * 5, 2),
                "currency": "CNY", "simulated": True}

    server.run(transport="streamable-http")

if __name__ == "__main__":
    main()
