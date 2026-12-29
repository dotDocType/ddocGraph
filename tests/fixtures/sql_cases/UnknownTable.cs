namespace Demo.Sql;

public class UnknownTable
{
    public async Task Load()
    {
        await _db.QueryAsync<int>("SELECT * FROM Vendas.[ResumoView] v JOIN Outro.dbo.Cliente c ON c.Id = v.Id");
    }
}
