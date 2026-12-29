namespace Demo.Sql;

public class SelectJoin
{
    public async Task Load()
    {
        await _db.QueryAsync<int>("SELECT * FROM dbo.Pedido p INNER JOIN dbo.Item i ON i.IdPedido = p.Id");
    }
}
